"""Gate drills: apply a small patch in a throwaway worktree and expect the gate to fail.

A drill is effective only when its target command fails after the patch is applied.  If the
command passes, the gate no longer detects the failure mode the drill was written for.
Everything is read-only outside the temporary worktree, which is removed in ``finally``.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config
from devkit.findings import HealthFinding

DEFAULT_DRILLS_DIR = ".devkit/drills"
DEFAULT_GATES_FILE = ".devkit/gates.toml"


def configured_path(root: Path, dotted: str, default: str) -> Path:
    return load_config(root).path_value(dotted, default) or (root / default)


@dataclass(frozen=True)
class DrillDefinition:
    name: str
    directory: Path
    command: str
    gate: str
    timeout_seconds: int = 120
    setup: str | None = None


@dataclass(frozen=True)
class DrillResult:
    name: str
    gate: str
    status: str  # effective | ineffective | error
    returncode: int | None
    output: str


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)
    if check and proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败：{proc.stderr.strip()[:200]}")
    return proc


def load_gates(root: Path) -> list[str]:
    path = configured_path(root, "governance.gates_file", DEFAULT_GATES_FILE)
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    names: list[str] = []
    for entry in document.get("gate") or []:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]:
            names.append(entry["name"])
    return sorted(dict.fromkeys(names))


def _parse_drill(directory: Path) -> DrillDefinition:
    try:
        document = tomllib.loads((directory / "drill.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"{directory}: drill.toml 无法解析：{exc}") from exc
    command = document.get("command")
    gate = document.get("gate")
    timeout = document.get("timeout_seconds", 120)
    setup = document.get("setup")
    if not isinstance(command, str) or not command.strip():
        raise ValueError(f"{directory}: drill.toml 缺少非空 command")
    if not isinstance(gate, str) or not gate.strip():
        raise ValueError(f"{directory}: drill.toml 缺少非空 gate")
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ValueError(f"{directory}: timeout_seconds 必须是正整数")
    if setup is not None and not isinstance(setup, str):
        raise ValueError(f"{directory}: setup 必须是字符串")
    return DrillDefinition(directory.name, directory, command.strip(), gate.strip(), timeout, setup)


def discover_drills(root: Path) -> list[DrillDefinition]:
    base = configured_path(root, "governance.drills_dir", DEFAULT_DRILLS_DIR)
    if not base.is_dir():
        return []
    drills: list[DrillDefinition] = []
    for directory in sorted((path for path in base.iterdir() if path.is_dir()), key=lambda path: path.name):
        if (directory / "drill.toml").is_file() and (directory / "change.patch").is_file():
            drills.append(_parse_drill(directory))
    return drills


def drill_coverage_findings(root: Path) -> list[HealthFinding]:
    gates = load_gates(root)
    drills = discover_drills(root)
    covered = {drill.gate for drill in drills}
    findings = [
        HealthFinding("drill-missing", gate, f"门禁 {gate} 在 gates 登记表中但没有演练")
        for gate in gates
        if gate not in covered
    ]
    for drill in drills:
        if gates and drill.gate not in gates:
            findings.append(HealthFinding(
                "drill-config",
                drill.name,
                f"演练 {drill.name} 指向未登记门禁 {drill.gate}",
            ))
    return findings


def _common_git_dir(root: Path) -> Path:
    proc = _git(root, "rev-parse", "--git-common-dir")
    path = Path(proc.stdout.strip())
    return (path if path.is_absolute() else root / path).resolve()


def _linked_dependencies(root: Path) -> tuple[str, ...]:
    return load_config(root).strings("isolation.linked_dependencies")


def _link_dependencies(root: Path, worktree: Path) -> None:
    main_root = _common_git_dir(root).parent
    for relative in _linked_dependencies(root):
        source = main_root / relative
        target = worktree / relative
        if not source.exists() or target.exists() or target.is_symlink():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(source)


def _unlink_dependency_links(root: Path, worktree: Path) -> None:
    for relative in _linked_dependencies(root):
        target = worktree / relative
        try:
            if target.is_symlink():
                target.unlink()
        except OSError:
            pass


def _tail(text: str, limit: int = 700) -> str:
    normalized = " ".join((text or "").split())
    return normalized if len(normalized) <= limit else "…" + normalized[-limit:]


def _run_command(worktree: Path, drill: DrillDefinition) -> DrillResult:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    if drill.setup:
        setup = subprocess.run(
            ["/bin/bash", "-lc", drill.setup],
            cwd=worktree,
            env=env,
            capture_output=True,
            text=True,
            timeout=drill.timeout_seconds,
            check=False,
        )
        if setup.returncode != 0:
            return DrillResult(
                drill.name, drill.gate, "error", setup.returncode,
                "setup failed: " + _tail((setup.stdout or "") + "\n" + (setup.stderr or "")),
            )
    try:
        proc = subprocess.run(
            ["/bin/bash", "-lc", drill.command],
            cwd=worktree,
            env=env,
            capture_output=True,
            text=True,
            timeout=drill.timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        output = _tail((exc.stdout or "") + "\n" + (exc.stderr or "") + f"\n超过 {drill.timeout_seconds}s 超时")
        return DrillResult(drill.name, drill.gate, "error", None, output)
    output = _tail((proc.stdout or "") + "\n" + (proc.stderr or ""))
    status = "effective" if proc.returncode != 0 else "ineffective"
    return DrillResult(drill.name, drill.gate, status, proc.returncode, output)


def run_drill(root: Path, drill: DrillDefinition, *, base_rev: str = "HEAD") -> DrillResult:
    """Run one drill in a temporary detached worktree and always remove that worktree."""
    temp_parent = Path(tempfile.mkdtemp(prefix=load_config(root).string("isolation.temp_prefix", "devkit-drill") + "-"))
    worktree = temp_parent / "wt"
    try:
        add = _git(root, "worktree", "add", "--detach", "-q", str(worktree), base_rev, check=False)
        if add.returncode != 0:
            return DrillResult(drill.name, drill.gate, "error", add.returncode, _tail(add.stderr))
        _link_dependencies(root, worktree)
        apply = _git(worktree, "apply", "--index", str((root / drill.directory / "change.patch").resolve()), check=False)
        if apply.returncode != 0:
            return DrillResult(
                drill.name,
                drill.gate,
                "error",
                apply.returncode,
                "patch apply failed: " + _tail(apply.stderr or apply.stdout),
            )
        return _run_command(worktree, drill)
    finally:
        _unlink_dependency_links(root, worktree)
        _git(root, "worktree", "remove", "--force", str(worktree), check=False)
        shutil.rmtree(temp_parent, ignore_errors=True)
        _git(root, "worktree", "prune", check=False)


def drill_result_findings(results: list[DrillResult]) -> list[HealthFinding]:
    findings: list[HealthFinding] = []
    for result in results:
        if result.status == "effective":
            continue
        if result.status == "ineffective":
            detail = f"演练 {result.name} 的破坏性补丁没有让门禁 {result.gate} 失败（命令退出码 0）"
        else:
            detail = f"演练 {result.name} 无法执行或补丁不再适用（输出：{result.output[:240]}）"
        findings.append(HealthFinding("drill-ineffective", result.name, detail))
    return findings

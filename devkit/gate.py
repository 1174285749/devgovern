"""Technology-neutral push gate orchestration.

The kernel owns clean-checkout isolation, content-addressed caching, machine-wide
locks, documentation-only narrowing and flaky signal capture.  Projects declare
which shell commands perform their static checks and test runs in ``devkit.toml``.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import fnmatch
import json
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable, Iterator

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config
from devkit.junit_results import parse_junit

ZERO_SHA = "0" * 40
GATE_VERSION = 1
RERUN_LIMIT = 30


class LockBusy(RuntimeError):
    pass


@dataclass(frozen=True)
class Verdict:
    ok: bool
    flaky: tuple[str, ...]
    reason: str


def _say(message: str, *, error: bool = False) -> None:
    print(f"devkit-gate：{message}", file=sys.stderr if error else sys.stdout, flush=True)


def child_env(base: dict[str, str], *, lock_env: str, lock_held: bool) -> dict[str, str]:
    env = {key: value for key, value in base.items() if not key.startswith("GIT_")}
    if lock_held:
        env[lock_env] = "1"
    return env


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    ).stdout.strip()


def common_dir(root: Path) -> Path:
    path = Path(_git(root, "rev-parse", "--git-common-dir"))
    return (path if path.is_absolute() else root / path).resolve()


def state_dir(root: Path) -> Path:
    name = load_config(root).string("project.gate_cache_name", "devkit-gate") or "devkit-gate"
    path = common_dir(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def lock_env_name(root: Path) -> str:
    return load_config(root).string("project.test_lock_env", "DEVKIT_TEST_LOCK_HELD") or "DEVKIT_TEST_LOCK_HELD"


@contextlib.contextmanager
def exclusive_lock(
    state: Path,
    *,
    wait: bool = True,
    label: str = "",
    lock_name: str = "test.lock",
    reentrant_env: str | None = None,
) -> Iterator[None]:
    if reentrant_env and os.environ.get(reentrant_env) == "1":
        yield
        return
    with open(state / lock_name, "a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            handle.seek(0)
            holder = handle.read().strip() or "unknown"
            if not wait:
                raise LockBusy(f"{lock_name} busy: {holder}") from None
            _say(f"waiting for machine-wide lock {lock_name} (holder: {holder})")
            fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        handle.truncate()
        handle.write(f"pid={os.getpid()} {label} started {datetime.now().isoformat(timespec='seconds')}")
        handle.flush()
        try:
            yield
        finally:
            handle.seek(0)
            handle.truncate()
            handle.flush()
            fcntl.flock(handle, fcntl.LOCK_UN)


def render(command: str, **values: object) -> str:
    rendered = command
    for key, value in values.items():
        rendered = rendered.replace("{" + key + "}", str(value))
    return rendered


def run_shell(command: str, cwd: Path, env: dict[str, str]) -> int:
    _say(command)
    return subprocess.run(command, cwd=cwd, env=env, shell=True, stdin=subprocess.DEVNULL, check=False).returncode


def static_failures(wt: Path, env: dict[str, str], sha: str) -> list[str]:
    cfg = load_config(wt)
    failures: list[str] = []
    for index, command in enumerate(cfg.strings("gate.static_commands"), 1):
        rendered = render(command, sha=sha, worktree=wt)
        if run_shell(rendered, wt, env) != 0:
            failures.append(f"static-{index}")
    return failures


def junit_failures(path: Path) -> tuple[str, ...] | None:
    try:
        return parse_junit(path).failed_nodeids
    except (OSError, ValueError):
        return None


def decide(rc: int, failed: tuple[str, ...] | None, rerun: Callable[[tuple[str, ...]], tuple[str, ...]]) -> Verdict:
    if rc == 0:
        return Verdict(True, (), "")
    if rc != 1:
        return Verdict(False, (), f"test command exited abnormally ({rc}); not rerunning")
    if not failed:
        return Verdict(False, (), "test failures could not be determined from JUnit XML")
    if len(failed) > RERUN_LIMIT:
        return Verdict(False, (), f"{len(failed)} failures exceed rerun limit {RERUN_LIMIT}; treating as real failures")
    _say(f"{len(failed)} first-run failures; serial rerun separates load-sensitive failures")
    still = rerun(failed)
    if still:
        return Verdict(False, (), "still failing after serial rerun:\n  " + "\n  ".join(still))
    return Verdict(True, tuple(failed), "")


def rerun_failures(wt: Path, env: dict[str, str], ids: tuple[str, ...]) -> tuple[str, ...]:
    command = load_config(wt).string("gate.rerun_command")
    if not command or not ids:
        return ids
    rendered = render(command, failed=shlex.join(ids), junit=wt / ".devkit-rerun-junit.xml")
    if run_shell(rendered, wt, env) == 0:
        return ()
    # Conservative generic semantics: without a runner-specific incremental cache,
    # a failing rerun keeps the original failure set rather than hiding some failures.
    return ids


def run_test_suite(wt: Path, env: dict[str, str]) -> Verdict:
    cfg = load_config(wt)
    command = cfg.string("gate.fast_command")
    if not command:
        return Verdict(False, (), "gate.fast_command is not declared")
    junit = wt / ".devkit-gate-junit.xml"
    reportlog = wt / ".devkit-gate-results.jsonl"
    workers = str(default_workers(wt))
    rendered = render(command, junit=junit, reportlog=reportlog, workers=workers, worktree=wt)
    rc = run_shell(rendered, wt, env)
    failed = () if rc == 0 else junit_failures(junit)
    verdict = decide(0 if rc == 0 else 1, failed, lambda ids: rerun_failures(wt, env, ids))
    if not verdict.ok:
        return verdict
    for index, post in enumerate(cfg.strings("gate.post_test_commands"), 1):
        rendered_post = render(post, junit=junit, reportlog=reportlog, workers=workers, worktree=wt)
        if run_shell(rendered_post, wt, env) != 0:
            return Verdict(False, (), f"post-test contract {index} failed")
    return verdict


def default_workers(root: Path) -> int:
    cfg = load_config(root)
    env_name = cfg.string("gate.workers_env", "DEVKIT_GATE_WORKERS") or "DEVKIT_GATE_WORKERS"
    override = os.environ.get(env_name, "").strip()
    if override.isdigit() and int(override) > 0:
        return int(override)
    return max(2, cfg.integer("gate.workers", os.cpu_count() or 2))


def docs_only_path(path: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def changed_files_since_merge_base(root: Path, sha: str, *, base_ref: str) -> list[str] | None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    base = subprocess.run(["git", "merge-base", base_ref, sha], cwd=root, capture_output=True, text=True, env=env)
    if base.returncode != 0 or not base.stdout.strip():
        return None
    diff = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base.stdout.strip(), sha],
        cwd=root, capture_output=True, text=True, env=env,
    )
    if diff.returncode != 0:
        return None
    return [item for item in diff.stdout.split("\0") if item]


def base_ref(root: Path) -> str:
    cfg = load_config(root)
    return cfg.string("project.remote_ref") or cfg.string("project.master_ref", "master") or "master"


def docs_only_change(root: Path, sha: str, *, base: str | None = None) -> bool:
    cfg = load_config(root)
    patterns = cfg.strings("gate.docs_only_patterns")
    if not patterns:
        return False
    files = changed_files_since_merge_base(root, sha, base_ref=base or base_ref(root))
    return bool(files) and all(docs_only_path(path, patterns) for path in files)


def stamp_file(state: Path, tree: str) -> Path:
    return state / "passed" / f"{tree}-v{GATE_VERSION}.json"


def verified_docs_only_base(root: Path, sha: str) -> str | None:
    cfg = load_config(root)
    patterns = cfg.strings("gate.docs_only_patterns")
    passed = state_dir(root) / "passed"
    if not patterns or not passed.is_dir():
        return None
    ancestors = set(_git(root, "rev-list", sha).splitlines())
    stamps = sorted(passed.glob(f"*-v{GATE_VERSION}.json"), key=lambda path: path.stat().st_mtime, reverse=True)
    for stamp in stamps:
        try:
            data = json.loads(stamp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        candidate = data.get("sha", "") if isinstance(data, dict) else ""
        if candidate not in ancestors or candidate == sha:
            continue
        files = changed_files_since_merge_base(root, sha, base_ref=candidate)
        if files and all(docs_only_path(path, patterns) for path in files):
            return candidate
    return None


def docs_only_candidate(root: Path, sha: str) -> bool:
    return docs_only_change(root, sha) or verified_docs_only_base(root, sha) is not None


def linked_dependencies(root: Path) -> tuple[str, ...]:
    return load_config(root).strings("isolation.linked_dependencies")


def discard_worktree(root: Path, dest: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    for rel in linked_dependencies(root):
        if (dest / rel).is_symlink():
            (dest / rel).unlink()
    subprocess.run(["git", "worktree", "remove", "--force", str(dest)], cwd=root, env=env, capture_output=True)
    shutil.rmtree(dest, ignore_errors=True)
    subprocess.run(["git", "worktree", "prune"], cwd=root, env=env, capture_output=True)


@contextlib.contextmanager
def clean_worktree(root: Path, sha: str, dest: Path) -> Iterator[Path]:
    discard_worktree(root, dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "worktree", "add", "--detach", "-q", str(dest), sha], cwd=root, check=True,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
    )
    try:
        main_root = common_dir(root).parent
        for rel in linked_dependencies(root):
            source, target = main_root / rel, dest / rel
            if source.exists() and target.parent.is_dir() and not target.exists():
                target.symlink_to(source)
        yield dest
    finally:
        discard_worktree(root, dest)


def run_docs_only_suite(wt: Path, env: dict[str, str]) -> Verdict:
    command = load_config(wt).string("gate.docs_only_command")
    if not command:
        return Verdict(False, (), "gate.docs_only_command is not declared")
    rc = run_shell(render(command, worktree=wt), wt, env)
    return Verdict(rc == 0, (), "" if rc == 0 else f"documentation-only check failed ({rc})")


def verify_in_worktree(wt: Path, sha: str, env: dict[str, str], *, docs_only: bool) -> Verdict:
    failures = static_failures(wt, env, sha)
    if failures:
        return Verdict(False, (), "static checks failed: " + ", ".join(failures))
    if docs_only:
        return run_docs_only_suite(wt, env)
    return run_test_suite(wt, env)


def gate_commit(root: Path, sha: str) -> Verdict:
    cfg = load_config(root)
    temp_name = cfg.string("project.gate_cache_name", "devkit-gate") or "devkit-gate"
    dest = Path(tempfile.gettempdir()) / temp_name / sha[:12]
    lock_env = lock_env_name(root)
    if docs_only_candidate(root, sha):
        with exclusive_lock(state_dir(root), label=f"docs-gate {sha[:10]}", lock_name="docs-verify.lock"), clean_worktree(root, sha, dest) as wt:
            env = child_env(dict(os.environ), lock_env=lock_env, lock_held=False)
            return verify_in_worktree(wt, sha, env, docs_only=True)
    with exclusive_lock(state_dir(root), label=f"gate {sha[:10]}", reentrant_env=lock_env), clean_worktree(root, sha, dest) as wt:
        env = child_env(dict(os.environ), lock_env=lock_env, lock_held=True)
        return verify_in_worktree(wt, sha, env, docs_only=False)


def record_flaky(state: Path, sha: str, ids: Iterable[str]) -> None:
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with open(state / "flaky.log", "a", encoding="utf-8") as handle:
        handle.writelines(f"{stamp}\t{sha}\t{node}\n" for node in ids)


def record_heartbeat(root: Path, sha: str, started: float, result: str) -> None:
    if os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("CI") == "true":
        return
    try:
        from devkit.heartbeat import append_heartbeat
        append_heartbeat("push-gate", sha, time.monotonic() - started, result)
    except Exception:
        pass


def verify(root: Path, rev: str, run_gate: Callable[[Path, str], Verdict] | None = None) -> int:
    started = time.monotonic()
    sha = _git(root, "rev-parse", "--verify", f"{rev}^{{commit}}")
    tree = _git(root, "rev-parse", f"{sha}^{{tree}}")
    state = state_dir(root)
    stamp = stamp_file(state, tree)
    if stamp.is_file():
        record_heartbeat(root, sha, started, "pass-cached")
        _say(f"{sha[:10]} content already verified; allowing")
        return 0
    verdict = (run_gate or gate_commit)(root, sha)
    minutes, seconds = divmod(int(time.monotonic() - started), 60)
    if not verdict.ok:
        record_heartbeat(root, sha, started, "fail")
        _say(f"{sha[:10]} failed after {minutes}m{seconds}s: {verdict.reason}", error=True)
        return 1
    if verdict.flaky:
        record_flaky(state, sha, verdict.flaky)
        _say(f"{len(verdict.flaky)} load-sensitive failures passed on serial rerun; recorded in flaky.log", error=True)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(json.dumps({
        "sha": sha,
        "tree": tree,
        "gate_version": GATE_VERSION,
        "flaky": list(verdict.flaky),
        "passed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }, ensure_ascii=False), encoding="utf-8")
    record_heartbeat(root, sha, started, "pass")
    _say(f"{sha[:10]} passed after {minutes}m{seconds}s; content stamp recorded")
    return 0


def direct_master_push_lines(lines: Iterable[str], master_ref: str) -> list[str]:
    ref = f"refs/heads/{master_ref}"
    return [line for line in lines if len(line.split()) == 4 and (line.split()[0] == ref or line.split()[2] == ref)]


def pre_push(root: Path, lines: Iterable[str]) -> int:
    cfg = load_config(root)
    master = cfg.string("project.master_ref", "master") or "master"
    master_lines = direct_master_push_lines(lines, master)
    if master_lines:
        env_name = cfg.string("project.break_glass_env", "DEVKIT_BREAK_GLASS") or "DEVKIT_BREAK_GLASS"
        if os.environ.get(env_name) != "1":
            _say(f"direct pushes to {master} are rejected; use the project review/queue flow", error=True)
            return 1
        _say(f"{env_name}=1: allowing explicit emergency direct push")
    _say("light pre-push checks passed")
    return 0


def system_load() -> tuple[float, int]:
    try:
        load = os.getloadavg()[0]
    except OSError:
        load = 0.0
    return load, os.cpu_count() or 1


def heavy(state: Path, command: list[str], *, budget_minutes: float) -> int:
    label = " ".join(command)[:120]
    loadavg, cpus = system_load()
    if loadavg > cpus:
        _say(f"machine load {loadavg:.1f} exceeds CPU count {cpus}; refusing heavy validation", error=True)
        return 4
    try:
        with exclusive_lock(state, wait=False, label=f"heavy {label}", lock_name="heavy-verify.lock"):
            proc = subprocess.Popen(command, start_new_session=True)
            try:
                return proc.wait(timeout=budget_minutes * 60)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                _say(f"heavy validation exceeded budget {budget_minutes:g} minutes; process group killed", error=True)
                return 3
    except LockBusy as exc:
        _say(f"another heavy validation is running ({exc}); not queueing", error=True)
        return 4


def main(argv: list[str] | None = None, *, root: Path | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify").add_argument("rev", nargs="?", default="HEAD")
    sub.add_parser("pre-push")
    sub.add_parser("locked").add_argument("command", nargs=argparse.REMAINDER)
    heavy_parser = sub.add_parser("heavy")
    heavy_parser.add_argument("--budget-minutes", type=float, required=True)
    heavy_parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    try:
        root = Path(_git(root or Path.cwd(), "rev-parse", "--show-toplevel"))
    except (subprocess.CalledProcessError, FileNotFoundError):
        root = None
    if args.cmd == "locked":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if root is None:
            return subprocess.run(command).returncode
        lock_env = lock_env_name(root)
        with exclusive_lock(state_dir(root), label=" ".join(command)[:120], reentrant_env=lock_env):
            return subprocess.run(command, env={**os.environ, lock_env: "1"}).returncode
    if root is None:
        _say("not inside a git repository", error=True)
        return 2
    if args.cmd == "heavy":
        command = args.command[1:] if args.command[:1] == ["--"] else args.command
        if not command:
            _say("heavy requires a command after --", error=True)
            return 2
        return heavy(state_dir(root), command, budget_minutes=args.budget_minutes)
    if args.cmd == "verify":
        return verify(root, args.rev)
    return pre_push(root, sys.stdin.read().splitlines())


if __name__ == "__main__":
    raise SystemExit(main())

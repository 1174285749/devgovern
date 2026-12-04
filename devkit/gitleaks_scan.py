#!/usr/bin/env python3
"""Locate the pinned gitleaks binary and run secret scans with consistent, redacted flags.

Version is pinned to v8.30.1 (spec 175 FR-6; released 2026-11-20, satisfies the 7-day rule).
Resolution order: ``$GITLEAKS`` → cache in the shared git dir → ``gitleaks`` on PATH with the
exact pinned version → verified download from the pinned GitHub release.  Every scan runs with
``--redact`` so secret values never reach logs or the baseline file (and baseline matching then
ignores the redacted fields by design, see gitleaks ``detect/baseline.go``).  Output is limited
to file/line/rule — never secret content.

Only the Python standard library is used here; this module intentionally knows nothing about
the audit product.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config

PINNED_VERSION = "8.30.1"
RELEASE_TAG = f"v{PINNED_VERSION}"
DOWNLOAD_BASE = f"https://github.com/gitleaks/gitleaks/releases/download/{RELEASE_TAG}"
ARCHIVE_SHA256 = {
    ("Darwin", "arm64"): "b40ab0ae55c505963e365f271a8d3846efbc170aa17f2607f13df610a9aeb6a5",
    ("Darwin", "x86_64"): "dfe101a4db2255fc85120ac7f3d25e4342c3c20cf749f2c20a18081af1952709",
    ("Linux", "x86_64"): "551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb",
    ("Linux", "aarch64"): "e4a487ee7ccd7d3a7f7ec08657610aa3606637dab924210b3aee62570fb4b080",
}
ARCHIVE_NAMES = {
    ("Darwin", "arm64"): "gitleaks_8.30.1_darwin_arm64.tar.gz",
    ("Darwin", "x86_64"): "gitleaks_8.30.1_darwin_x64.tar.gz",
    ("Linux", "x86_64"): "gitleaks_8.30.1_linux_x64.tar.gz",
    ("Linux", "aarch64"): "gitleaks_8.30.1_linux_arm64.tar.gz",
}
DEFAULT_BASELINE = "gitleaks-baseline.json"


class GitleaksError(RuntimeError):
    pass


def _say(message: str, *, error: bool = False) -> None:
    print(f"gitleaks-scan：{message}", file=sys.stderr if error else sys.stdout, flush=True)


def git_common_dir(root: Path) -> Path | None:
    proc = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=root,
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return None
    path = Path(proc.stdout.strip())
    return (path if path.is_absolute() else root / path).resolve()


def cache_dir(root: Path) -> Path:
    """Shared cache for the pinned binary.

    Anchored at the git common dir of the repository this script lives in (worktrees share one
    ``.git``), so the download happens once per machine no matter which repository is scanned.
    Falls back to the scan target's git dir, then to a user-level cache.
    """
    anchors: list[Path] = []
    script_repo = git_common_dir(Path(__file__).resolve().parent)
    if script_repo is not None:
        anchors.append(script_repo)
    target_repo = git_common_dir(root)
    if target_repo is not None and target_repo not in anchors:
        anchors.append(target_repo)
    cache_name = load_config(root).string("project.tool_cache_name", "devkit-tools") or "devkit-tools"
    for anchor in anchors:
        try:
            path = anchor / cache_name
            path.mkdir(parents=True, exist_ok=True)
            return path
        except OSError:
            continue
    fallback = Path.home() / ".cache" / cache_name
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def binary_version(binary: Path) -> str | None:
    try:
        proc = subprocess.run([str(binary), "version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip().splitlines()[0].strip() if proc.stdout.strip() else None


def platform_key() -> tuple[str, str] | None:
    key = (platform.system(), platform.machine())
    return key if key in ARCHIVE_NAMES else None


def download_pinned(dest: Path) -> Path:
    key = platform_key()
    if key is None:
        raise GitleaksError(f"没有 {platform.system()}/{platform.machine()} 的固定版本预编译包；"
                            "请用 brew install gitleaks 或设置 GITLEAKS 环境变量")
    name = ARCHIVE_NAMES[key]
    expected = ARCHIVE_SHA256[key]
    url = f"{DOWNLOAD_BASE}/{name}"
    _say(f"下载固定版本 gitleaks {PINNED_VERSION}（{url}）…")
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            payload = response.read()
    except (OSError, urllib.error.URLError) as exc:
        raise GitleaksError(f"下载失败：{exc}") from exc
    digest = hashlib.sha256(payload).hexdigest()
    if digest != expected:
        raise GitleaksError(f"下载校验失败：sha256 {digest} != 固定值 {expected}，拒绝使用")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
            member = archive.getmember("gitleaks")
            extracted = archive.extractfile(member)
            if extracted is None:
                raise GitleaksError("压缩包里没有 gitleaks 可执行文件")
            target = Path(tmp) / "gitleaks"
            target.write_bytes(extracted.read())
        target.chmod(0o755)
        shutil.move(str(target), str(dest / "gitleaks"))
    return dest / "gitleaks"


def ensure_binary(root: Path) -> Path:
    """Pinned gitleaks binary, downloading into the shared git-dir cache when necessary."""
    override = os.environ.get("GITLEAKS", "").strip()
    candidates: list[Path] = []
    if override:
        candidates.append(Path(override))
    candidates.append(cache_dir(root) / "gitleaks")
    on_path = shutil.which("gitleaks")
    if on_path:
        candidates.append(Path(on_path))
    for candidate in candidates:
        if candidate.is_file() and binary_version(candidate) == PINNED_VERSION:
            return candidate
    if override and candidates[0].is_file():
        raise GitleaksError(f"GITLEAKS={override} 版本是 {binary_version(candidates[0])}，"
                            f"不是固定版本 {PINNED_VERSION}")
    target = cache_dir(root)
    binary = download_pinned(target)
    if binary_version(binary) != PINNED_VERSION:
        raise GitleaksError(f"下载的 gitleaks 版本异常：{binary_version(binary)}")
    return binary


def scan_command(binary: Path, mode: str, root: Path, *, baseline: Path | None,
                 log_opts: str | None, report: Path) -> list[str]:
    command = [str(binary), "detect" if mode == "detect" else "protect",
               "--redact", "--no-color", "--exit-code", "1",
               "--report-format", "json", "--report-path", str(report),
               "--source", str(root)]
    if mode == "staged":
        command.append("--staged")
    if mode == "detect" and log_opts:
        command.extend(["--log-opts", log_opts])
    if baseline is not None and baseline.is_file():
        command.extend(["--baseline-path", str(baseline)])
    return command


def read_findings(report: Path) -> list[dict]:
    """Finding dicts from a written report; empty when the scan was clean or wrote nothing."""
    try:
        data = json.loads(report.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def describe_finding(finding: dict) -> str:
    """file:line:rule(+commit) — never the secret itself (report is written with --redact)."""
    location = f"{finding.get('File', '?')}:{finding.get('StartLine', '?')}"
    rule = finding.get("RuleID", "?")
    commit = str(finding.get("Commit", "") or "")[:10]
    return f"{location} {rule}" + (f"（提交 {commit}）" if commit else "（未提交内容）")


def run_scan(root: Path, *, mode: str, baseline: Path | None, log_opts: str | None,
             report: Path | None) -> int:
    try:
        binary = ensure_binary(root)
    except GitleaksError as exc:
        _say(f"无法取得固定版本 gitleaks：{exc}", error=True)
        return 2
    report_given = report is not None
    if report is None:
        handle = tempfile.NamedTemporaryFile(prefix="gitleaks-report-", suffix=".json", delete=False)
        handle.close()
        report = Path(handle.name)
    try:
        command = scan_command(binary, mode, root, baseline=baseline, log_opts=log_opts, report=report)
        proc = subprocess.run(command, cwd=root, capture_output=True, text=True)
        combined = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode == 0:
            _say(f"密钥扫描通过（{mode}）：未发现新密钥。")
            return 0
        if proc.returncode == 1:
            findings = read_findings(report)
            _say(f"密钥扫描发现 {len(findings) or '若干'} 处新密钥"
                 "（报告已 --redact，这里只给位置与规则，不输出密钥内容）：", error=True)
            for finding in findings[:20]:
                print(f"  - {describe_finding(finding)}", file=sys.stderr)
            _say("处置：真实密钥立即吊销轮换并从历史中清除；确属误报经用户批准后补进 "
                 f"{baseline or DEFAULT_BASELINE}（受保护文件，需 Protected-Change-Approved 标记）。", error=True)
            return 1
        _say(f"gitleaks 异常退出（退出码 {proc.returncode}）：{combined.strip()[-300:]}", error=True)
        return 2
    finally:
        if not report_given:
            report.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=["staged", "detect"], help="staged=暂存内容；detect=git 历史")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--baseline", type=Path, default=None,
                        help=f"基线路径（缺省 {DEFAULT_BASELINE}，存在才用）")
    parser.add_argument("--log-opts", default=None, help="detect 模式的 git log 范围，如 abc..HEAD")
    parser.add_argument("--report", type=Path, default=None, help="写出 JSON 报告（redacted）")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    baseline = args.baseline
    if baseline is None:
        configured = load_config(root).string("gitleaks.baseline", DEFAULT_BASELINE) or DEFAULT_BASELINE
        candidate = root / configured
        baseline = candidate if candidate.is_file() else None
    return run_scan(root, mode=args.mode, baseline=baseline, log_opts=args.log_opts, report=args.report)


if __name__ == "__main__":
    sys.exit(main())

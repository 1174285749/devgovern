"""Expiry validation and scanning for temporary exceptions (spec 179 FR-4).

Only the Python standard library plus ``git`` subprocesses are used here.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config
from devkit.findings import HealthFinding

EXPIRES_RE = re.compile(r"\bexpires=(\d{4}-\d{2}-\d{2})\b")
COMPAT_RE = re.compile(r"^\s*(?:#|//)\s*compat-until:\s*(\d{4}-\d{2}-\d{2})\s+(.+?)\s*$")
DEFAULT_SOURCE_SUFFIXES = {".py", ".sh", ".ts", ".tsx", ".js", ".jsx", ".vue", ".toml", ".yaml", ".yml"}
DEFAULT_SKIP_PARTS = {"__pycache__", "node_modules"}


def _date(value: str) -> datetime | None:
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def known_failure_entries(path: Path) -> list[tuple[int, str, str, datetime | None]]:
    """(line number, nodeid, raw line, expiry) for non-comment known-failure rows."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries: list[tuple[int, str, str, datetime | None]] = []
    for number, raw in enumerate(lines, start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        nodeid = re.split(r"\s+—\s+|\s+--\s+", line, maxsplit=1)[0].strip()
        match = EXPIRES_RE.search(line)
        expires = _date(match.group(1)) if match else None
        entries.append((number, nodeid, line, expires))
    return entries


def validate_known_failures(path: Path) -> list[str]:
    """Format violations: every entry must carry a parseable expires=YYYY-MM-DD."""
    violations: list[str] = []
    for number, nodeid, line, expires in known_failure_entries(path):
        if "expires=" not in line:
            violations.append(f"{path}:{number} {nodeid}: known failure 缺少 expires=YYYY-MM-DD")
        elif expires is None:
            violations.append(f"{path}:{number} {nodeid}: expires 日期无法解析")
    return violations


def known_failure_expiry_findings(path: Path, *, now: datetime | None = None) -> list[HealthFinding]:
    now = now or datetime.now(timezone.utc)
    findings: list[HealthFinding] = []
    for _number, nodeid, _line, expires in known_failure_entries(path):
        if expires is not None and expires.date() < now.date():
            findings.append(HealthFinding(
                "expiry-known-failure",
                nodeid or f"line-{_number}",
                f"{path} 第 {_number} 行已于 {expires.date()} 到期：{nodeid}",
            ))
    return findings


def _scan_files(root: Path, scan_roots: tuple[str, ...] | None = None, suffixes: set[str] | None = None, skip_parts: set[str] | None = None):
    cfg = load_config(root)
    if scan_roots is None:
        scan_roots = cfg.strings("expiry.scan_roots", (".",))
    suffixes = suffixes or set(cfg.strings("expiry.source_suffixes", tuple(sorted(DEFAULT_SOURCE_SUFFIXES))))
    skip_parts = skip_parts or set(cfg.strings("expiry.skip_parts", tuple(sorted(DEFAULT_SKIP_PARTS))))
    for relative in scan_roots:
        base = root / relative
        if not base.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [name for name in dirnames if name not in skip_parts and not name.startswith(".")]
            for filename in filenames:
                path = Path(dirpath) / filename
                if path.suffix in suffixes:
                    yield path


def compat_expiry_findings(root: Path, *, now: datetime | None = None) -> list[HealthFinding]:
    now = now or datetime.now(timezone.utc)
    findings: list[HealthFinding] = []
    for path in _scan_files(root):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(lines, start=1):
            match = COMPAT_RE.match(line)
            if not match:
                continue
            expires = _date(match.group(1))
            if expires is not None and expires.date() < now.date():
                rel = path.relative_to(root).as_posix()
                reason = match.group(2)
                findings.append(HealthFinding(
                    "expiry-compat",
                    rel,
                    f"{rel}:{number} 兼容层已于 {expires.date()} 到期：{reason}",
                ))
    return findings


def validate_cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate spec-179 expiry formats")
    parser.add_argument("command", choices=["check-known-failures"])
    parser.add_argument("--path", type=Path, default=None)
    args = parser.parse_args(argv)
    configured = load_config().path_value("expiry.known_failures", "known_failures.txt")
    violations = validate_known_failures(args.path or configured)
    if violations:
        print("known-failure 到期格式检查失败：", file=sys.stderr)
        for violation in violations:
            print(f"  - {violation}", file=sys.stderr)
        return 1
    print("known-failure 到期格式检查通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(validate_cli())


def _parse_iso(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def redline_override_expiry_findings(state_dir: Path, *, now: datetime | None = None) -> list[HealthFinding]:
    """REDLINE_OVERRIDE rows older than 14 days with no recorded resolution."""
    now = now or datetime.now(timezone.utc)
    path = state_dir / "redline-overrides.jsonl"
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    try:
        import json
        resolutions = json.loads((state_dir / "redline-resolutions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        resolutions = {}
    findings: list[HealthFinding] = []
    import json
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        at = _parse_iso(row.get("at"))
        if at is None or (now - at).days < 14:
            continue
        nightly_commit = str(row.get("nightly_commit") or "")
        nodeids = set(row.get("nodeids") or [])
        resolved = False
        for item in resolutions.values() if isinstance(resolutions, dict) else []:
            if not isinstance(item, dict):
                continue
            if nightly_commit and item.get("nightly_commit") != nightly_commit:
                continue
            if nodeids and not nodeids.issubset(set(item.get("nodeids") or [])):
                continue
            resolved_at = _parse_iso(item.get("resolved_at"))
            if resolved_at is None or resolved_at >= at:
                resolved = True
                break
        if not resolved:
            key = (nightly_commit or str(row.get("branch_sha") or "unknown"))[:12]
            findings.append(HealthFinding(
                "expiry-redline-override",
                key,
                f"REDLINE_OVERRIDE 自 {at.date()} 起超过 14 天未见对应修复记录：{row.get('reason') or '未填原因'}",
            ))
    return findings


def protected_approval_expiry_findings(root: Path, *, now: datetime | None = None) -> list[HealthFinding]:
    """Best-effort scan for protected-change approvals older than 14 days.

    A later commit is treated as the corresponding fix only when it touches one of the same
    protected paths and its subject starts with fix/修复.  This deliberately reports uncertain
    cases instead of silently forgetting temporary exceptions.
    """
    now = now or datetime.now(timezone.utc)
    proc = subprocess.run(
        ["git", "log", "--format=%H%x09%ct%x09%s%x09%B%x1e", load_config(root).string("project.master_ref", "master") or "master"],
        cwd=root,
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        return []
    try:
        from devkit.check_protected import load_manifest, matches_any
        entries = load_manifest(root)
    except Exception:
        entries = []
    commits: list[tuple[str, int, str, str, list[str]]] = []
    for record in proc.stdout.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        parts = record.split("\t", 3)
        if len(parts) < 4:
            continue
        sha, stamp, subject, body = parts[0], parts[1], parts[2], parts[3]
        try:
            ts = int(stamp)
        except ValueError:
            continue
        diff = subprocess.run(
            ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", sha],
            cwd=root,
            capture_output=True,
            text=True,
        )
        files = diff.stdout.splitlines() if diff.returncode == 0 else []
        commits.append((sha, ts, subject, body, files))
    findings: list[HealthFinding] = []
    for index, (sha, ts, subject, body, files) in enumerate(commits):
        if "Protected-Change-Approved:" not in body:
            continue
        age = now.timestamp() - ts
        if age < 14 * 86400:
            continue
        protected_files = [path for path in files if entries and matches_any(path, [g for e in entries for g in e["globs"]])]
        if not protected_files:
            continue
        fixed = False
        for later_sha, _later_ts, later_subject, _later_body, later_files in commits[:index]:
            if not (later_subject.lower().startswith("fix") or later_subject.startswith("修复")):
                continue
            if set(protected_files) & set(later_files):
                fixed = True
                break
        if not fixed:
            findings.append(HealthFinding(
                "expiry-protected-approval",
                sha[:12],
                f"受保护文件批准 {sha[:12]}（{subject}）超过 14 天；未识别到对应修复提交",
            ))
    return findings

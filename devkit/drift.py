"""Repository and worktree drift scan (spec 179 FR-5).

The scan is read-only: it never cleans, deletes, commits, stashes or pushes.  Only the
Python standard library plus the ``git`` executable are used.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config
from devkit.gitops import run_git
from devkit.findings import HealthFinding

DEFAULT_PARALLEL_LIMIT = 6
BEHIND_LIMIT = 10
STALE_COMMIT_SECONDS = 3 * 24 * 3600
UNCOMMITTED_SECONDS = 4 * 3600
UNPUSHED_COUNT_LIMIT = 20
UNPUSHED_AGE_SECONDS = 3 * 24 * 3600


def _parallel_env_name(root: Path) -> str:
    return load_config(root).string("project.parallel_limit_env", "DEVKIT_PARALLEL_LIMIT") or "DEVKIT_PARALLEL_LIMIT"


@dataclass(frozen=True)
class WorktreeEntry:
    path: Path
    head: str
    branch: str | None
    detached: bool


@dataclass(frozen=True)
class ActiveWorktree:
    path: Path
    branch: str
    merged: bool
    dirty: bool
    dirty_paths: tuple[str, ...]
    last_commit_at: int | None
    behind_master: int


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run_git(root, *args, check=check)


def _git_out(root: Path, *args: str) -> str:
    return _git(root, *args).stdout.strip()


def worktree_entries(root: Path) -> list[WorktreeEntry]:
    proc = _git(root, "worktree", "list", "--porcelain", check=False)
    if proc.returncode != 0:
        return []
    entries: list[WorktreeEntry] = []
    current: dict[str, object] = {}

    def finish() -> None:
        if not current.get("path"):
            return
        branch = current.get("branch")
        entries.append(WorktreeEntry(
            path=Path(str(current["path"])),
            head=str(current.get("head") or ""),
            branch=str(branch) if branch else None,
            detached=bool(current.get("detached")),
        ))

    for line in proc.stdout.splitlines() + [""]:
        if not line:
            finish()
            current = {}
            continue
        if line.startswith("worktree "):
            finish()
            current = {"path": line[len("worktree "):]}
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD "):]
        elif line == "detached":
            current["detached"] = True
        elif line.startswith("branch "):
            ref = line[len("branch "):]
            current["branch"] = ref.removeprefix("refs/heads/")
    return entries


def status_paths(path: Path) -> tuple[str, ...]:
    proc = _git(path, "status", "--porcelain=v1", "-z", "--untracked-files=all", check=False)
    if proc.returncode != 0 or not proc.stdout:
        return ()
    rows: list[str] = []
    for record in proc.stdout.split("\0"):
        if len(record) >= 4 and record[:2] != "!!":
            rows.append(record[3:])
    return tuple(rows)


def _is_ancestor(root: Path, ancestor: str, descendant: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", ancestor, descendant, check=False).returncode == 0


def _commit_timestamp(root: Path, ref: str) -> int | None:
    proc = _git(root, "log", "-1", "--format=%ct", ref, check=False)
    if proc.returncode != 0:
        return None
    try:
        return int(proc.stdout.strip())
    except ValueError:
        return None


def _count_commits(root: Path, rev_range: str) -> int | None:
    proc = _git(root, "rev-list", "--count", rev_range, check=False)
    if proc.returncode != 0:
        return None
    try:
        return int(proc.stdout.strip())
    except ValueError:
        return None


def _ref_exists(root: Path, ref: str) -> bool:
    return _git(root, "rev-parse", "--verify", "--quiet", ref, check=False).returncode == 0


def active_task_worktrees(root: Path, *, master_ref: str = "master") -> list[ActiveWorktree]:
    """Checked-out task branches, including merged branches kept alive by dirty worktrees."""
    if not _ref_exists(root, master_ref):
        return []
    active: list[ActiveWorktree] = []
    for entry in worktree_entries(root):
        if entry.detached or not entry.branch or entry.branch == master_ref:
            continue
        paths = status_paths(entry.path)
        merged = _is_ancestor(root, entry.branch, master_ref)
        dirty = bool(paths)
        if merged and not dirty:
            continue
        behind = _count_commits(root, f"{entry.branch}..{master_ref}")
        active.append(ActiveWorktree(
            path=entry.path,
            branch=entry.branch,
            merged=merged,
            dirty=dirty,
            dirty_paths=paths,
            last_commit_at=_commit_timestamp(root, entry.branch),
            behind_master=behind if behind is not None else 0,
        ))
    return active


def _read_dotenv_parallel_limit(root: Path) -> int | None:
    try:
        lines = (root / ".env").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if key.strip() != _parallel_env_name(root):
            continue
        value = value.strip().strip('"').strip("'")
        try:
            parsed = int(value)
        except ValueError:
            return None
        return parsed if parsed > 0 else None
    return None


def parallel_limit(root: Path, *, explicit: int | None = None) -> int:
    if explicit is not None and explicit > 0:
        return explicit
    env_value = os.environ.get(_parallel_env_name(root), "").strip()
    if env_value:
        try:
            parsed = int(env_value)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return _read_dotenv_parallel_limit(root) or load_config(root).integer("project.parallel_limit_default", DEFAULT_PARALLEL_LIMIT)


def _stash_findings(root: Path) -> list[HealthFinding]:
    proc = _git(root, "stash", "list", check=False)
    count = len([line for line in proc.stdout.splitlines() if line.strip()]) if proc.returncode == 0 else 0
    if not count:
        return []
    return [HealthFinding(
        "drift-stash",
        "git-stash",
        f"git stash 有 {count} 条；临时例外没有被遗忘机制覆盖",
    )]


def _unpushed_findings(
    root: Path,
    *,
    now: datetime,
    master_ref: str,
    remote_ref: str,
    count_limit: int,
    age_seconds: int,
) -> list[HealthFinding]:
    if not _ref_exists(root, master_ref):
        return []
    if not _ref_exists(root, remote_ref):
        return [HealthFinding(
            "drift-unpushed-master",
            master_ref,
            f"本地缺少远端引用 {remote_ref}，无法证明 master 有异地备份",
        )]
    ahead = _count_commits(root, f"{remote_ref}..{master_ref}") or 0
    if not ahead:
        return []
    proc = _git(root, "log", "--reverse", "--format=%ct", f"{remote_ref}..{master_ref}", check=False)
    stamps = [int(line) for line in proc.stdout.splitlines() if line.strip().isdigit()]
    oldest = min(stamps) if stamps else None
    too_many = ahead > count_limit
    too_old = oldest is not None and now.timestamp() - oldest > age_seconds
    if not (too_many or too_old):
        return []
    age_days = (now.timestamp() - oldest) / 86400 if oldest is not None else -1
    return [HealthFinding(
        "drift-unpushed-master",
        master_ref,
        f"本地 master 领先 {remote_ref} {ahead} 个提交，最早未推送提交约 {age_days:.1f} 天",
    )]


def _oldest_dirty_mtime(worktree: ActiveWorktree) -> float | None:
    mtimes: list[float] = []
    for relative in worktree.dirty_paths:
        path = worktree.path / relative
        try:
            mtimes.append(path.stat().st_mtime)
        except OSError:
            continue
    return min(mtimes) if mtimes else None


def _active_findings(
    active: list[ActiveWorktree],
    *,
    now: datetime,
    limit: int,
    behind_limit: int,
    stale_commit_seconds: int,
    uncommitted_seconds: int,
) -> list[HealthFinding]:
    findings: list[HealthFinding] = []
    if len(active) > limit:
        findings.append(HealthFinding(
            "drift-active-tasks",
            "active-count",
            f"活跃任务 {len(active)} 个，超过并行上限 {limit}",
        ))
    for item in active:
        reasons: list[str] = []
        if item.behind_master > behind_limit:
            reasons.append(f"落后 master {item.behind_master} 个提交")
        if item.last_commit_at is not None and now.timestamp() - item.last_commit_at > stale_commit_seconds:
            reasons.append(f"最后提交超过 {stale_commit_seconds // 86400} 天")
        if reasons:
            findings.append(HealthFinding(
                "drift-stale-branch",
                item.branch,
                f"活跃分支 {item.branch}：" + "；".join(reasons),
            ))
        oldest = _oldest_dirty_mtime(item)
        if oldest is not None and now.timestamp() - oldest > uncommitted_seconds:
            findings.append(HealthFinding(
                "drift-uncommitted",
                item.branch,
                f"活跃分支 {item.branch} 的未提交改动最早已超过 {uncommitted_seconds // 3600} 小时：{item.path}",
            ))
    return findings


def _nightly_findings(root: Path, *, state_dir: Path | None, master_ref: str) -> list[HealthFinding]:
    if state_dir is None:
        return []
    try:
        payload = json.loads((state_dir / "last-run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    tested = str(payload.get("commit") or "")
    if not tested:
        return []
    expected = str(payload.get("master_at_start") or "")
    if not expected and payload.get("started_at") and _ref_exists(root, master_ref):
        # Compatibility with pre-spec-179 last-run files: approximate the then-current
        # master by commit timestamps.  New nightly runs write master_at_start exactly.
        try:
            when = datetime.fromtimestamp(float(payload["started_at"]), timezone.utc).isoformat()
        except (TypeError, ValueError, OverflowError):
            when = ""
        if when:
            expected = _git_out(root, "rev-list", "-1", f"--before={when}", master_ref) if _git(
                root, "rev-list", "-1", f"--before={when}", master_ref, check=False,
            ).returncode == 0 else ""
    if not expected or tested == expected:
        return []
    return [HealthFinding(
        "drift-nightly-commit",
        "nightly-full",
        f"夜间测试提交 {tested[:12]} 不是当时本地 master {expected[:12]}",
    )]


def scan_drift(
    root: Path,
    *,
    now: datetime | None = None,
    parallel_limit: int | None = None,
    state_dir: Path | None = None,
    master_ref: str | None = None,
    remote_ref: str | None = None,
) -> list[HealthFinding]:
    """Read-only drift scan used by ``make health`` and the nightly report."""
    now = now or datetime.now(timezone.utc)
    cfg = load_config(root)
    master_ref = master_ref or cfg.string("project.master_ref", "master") or "master"
    if remote_ref is None:
        remote_ref = cfg.string("project.remote_ref")
    if remote_ref is None:
        remotes = _git(root, "remote", check=False).stdout.splitlines()
        remote_ref = (remotes[0] + "/" + master_ref) if remotes else master_ref
    findings: list[HealthFinding] = []
    findings.extend(_stash_findings(root))
    findings.extend(_unpushed_findings(
        root,
        now=now,
        master_ref=master_ref,
        remote_ref=remote_ref,
        count_limit=cfg.integer("drift.unpushed_count_limit", UNPUSHED_COUNT_LIMIT),
        age_seconds=cfg.integer("drift.unpushed_age_days", UNPUSHED_AGE_SECONDS // 86400) * 86400,
    ))
    active = active_task_worktrees(root, master_ref=master_ref)
    findings.extend(_active_findings(
        active,
        now=now,
        limit=globals()["parallel_limit"](root, explicit=parallel_limit),
        behind_limit=cfg.integer("drift.behind_limit", BEHIND_LIMIT),
        stale_commit_seconds=cfg.integer("drift.stale_commit_days", STALE_COMMIT_SECONDS // 86400) * 86400,
        uncommitted_seconds=cfg.integer("drift.uncommitted_hours", UNCOMMITTED_SECONDS // 3600) * 3600,
    ))
    findings.extend(_nightly_findings(root, state_dir=state_dir, master_ref=master_ref))
    # Same-domain overlap checks can be added here when a project declares domain ownership.
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--parallel-limit", type=int)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    findings = scan_drift(args.root, parallel_limit=args.parallel_limit, state_dir=args.state_dir)
    if args.json:
        print(json.dumps([finding.__dict__ for finding in findings], ensure_ascii=False, indent=2))
    elif findings:
        for finding in findings:
            print(f"{finding.category}: {finding.detail}")
    else:
        print("drift-ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

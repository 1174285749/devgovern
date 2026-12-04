"""Repository/worktree drift scanning for spec 179 FR-5."""

import json
import os
from pathlib import Path
import subprocess
from datetime import datetime, timedelta, timezone

from devkit.drift import active_task_worktrees, parallel_limit, scan_drift

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def git(root: Path, *args: str, env: dict[str, str] | None = None) -> str:
    merged_env = dict(os.environ)
    if env:
        merged_env.update(env)
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=merged_env)
    assert proc.returncode == 0, f"git {' '.join(args)}: {proc.stderr}"
    return proc.stdout.strip()


def commit_file(root: Path, name: str, text: str, message: str, when: datetime) -> str:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    git(root, "add", name)
    stamp = when.isoformat()
    git(root, "commit", "-qm", message, env={"GIT_AUTHOR_DATE": stamp, "GIT_COMMITTER_DATE": stamp})
    return git(root, "rev-parse", "HEAD")


def make_repo(tmp_path: Path) -> tuple[Path, Path]:
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare", "-q", "-b", "master")
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tester")
    commit_file(root, "base.txt", "base\n", "base", NOW - timedelta(days=10))
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "-q", "-u", "origin", "master")
    return root, remote


def add_worktree(root: Path, path: Path, branch: str, start: str = "master") -> Path:
    git(root, "worktree", "add", "-q", "-b", branch, str(path), start)
    git(path, "config", "user.email", "t@example.com")
    git(path, "config", "user.name", "tester")
    return path


def categories(findings):
    return {finding.category for finding in findings}


def test_stash_is_reported(tmp_path):
    root, _remote = make_repo(tmp_path)
    (root / "base.txt").write_text("changed\n", encoding="utf-8")
    git(root, "stash", "push", "-qm", "temporary")

    findings = scan_drift(root, now=NOW, parallel_limit=6)

    assert "drift-stash" in categories(findings)


def test_unpushed_master_count_and_age_are_reported(tmp_path):
    root, _remote = make_repo(tmp_path)
    commit_file(root, "old.txt", "old\n", "old unpushed", NOW - timedelta(days=4))

    findings = scan_drift(root, now=NOW, parallel_limit=6)

    matching = [finding for finding in findings if finding.category == "drift-unpushed-master"]
    assert len(matching) == 1
    assert "1 个" in matching[0].detail or "1" in matching[0].detail


def test_unpushed_count_over_twenty_is_reported_even_when_new(tmp_path):
    root, _remote = make_repo(tmp_path)
    for index in range(21):
        commit_file(root, f"c{index}.txt", "x\n", f"c{index}", NOW - timedelta(hours=1))

    findings = scan_drift(root, now=NOW, parallel_limit=6)

    assert "drift-unpushed-master" in categories(findings)


def test_unpushed_thresholds_come_from_devkit_config(tmp_path):
    root, _remote = make_repo(tmp_path)
    commit_file(root, "old.txt", "old\n", "old unpushed", NOW - timedelta(days=4))
    (root / "devkit.toml").write_text(
        "[drift]\nunpushed_count_limit = 5\nunpushed_age_days = 10\n",
        encoding="utf-8",
    )

    assert "drift-unpushed-master" not in categories(scan_drift(root, now=NOW, parallel_limit=6))

    (root / "devkit.toml").write_text(
        "[drift]\nunpushed_count_limit = 0\nunpushed_age_days = 10\n",
        encoding="utf-8",
    )
    assert "drift-unpushed-master" in categories(scan_drift(root, now=NOW, parallel_limit=6))


def test_active_task_count_excludes_detached_and_merged_clean_but_counts_merged_dirty(tmp_path):
    root, _remote = make_repo(tmp_path)
    unmerged = add_worktree(root, tmp_path / "wt-unmerged", "feature-unmerged")
    commit_file(unmerged, "feature.txt", "work\n", "feature work", NOW - timedelta(hours=2))

    add_worktree(root, tmp_path / "wt-merged-clean", "feature-merged-clean")
    merged_dirty = add_worktree(root, tmp_path / "wt-merged-dirty", "feature-merged-dirty")
    (merged_dirty / "dirty.txt").write_text("dirty\n", encoding="utf-8")

    detached = tmp_path / "wt-detached"
    git(root, "worktree", "add", "--detach", "-q", str(detached), "master")

    active = active_task_worktrees(root)
    by_branch = {item.branch: item for item in active}

    assert "feature-unmerged" in by_branch
    assert "feature-merged-clean" not in by_branch
    assert "feature-merged-dirty" in by_branch
    assert all(item.branch != "master" for item in active)
    assert not any(item.path == detached for item in active)

    findings = scan_drift(root, now=NOW, parallel_limit=1)
    assert "drift-active-tasks" in categories(findings)
    findings = scan_drift(root, now=NOW, parallel_limit=3)
    assert "drift-active-tasks" not in categories(findings)


def test_parallel_limit_reads_environment_then_dotenv_then_default(tmp_path, monkeypatch):
    root, _remote = make_repo(tmp_path)
    monkeypatch.delenv("DEVKIT_PARALLEL_LIMIT", raising=False)
    (root / "devkit.toml").write_text('[project]\nparallel_limit_env = "DEVKIT_PARALLEL_LIMIT"\n', encoding="utf-8")
    assert parallel_limit(root) == 6
    (root / ".env").write_text("DEVKIT_PARALLEL_LIMIT=4\n", encoding="utf-8")
    assert parallel_limit(root) == 4
    monkeypatch.setenv("DEVKIT_PARALLEL_LIMIT", "2")
    assert parallel_limit(root) == 2
    assert parallel_limit(root, explicit=9) == 9


def test_stale_active_branch_reports_behind_master_and_old_last_commit(tmp_path):
    root, _remote = make_repo(tmp_path)
    stale = add_worktree(root, tmp_path / "wt-stale", "feature-stale")
    commit_file(stale, "stale.txt", "old\n", "stale work", NOW - timedelta(days=5))
    for index in range(11):
        commit_file(root, f"m{index}.txt", "x\n", f"m{index}", NOW - timedelta(hours=2))

    findings = scan_drift(root, now=NOW, parallel_limit=6)

    stale_findings = [finding for finding in findings if finding.category == "drift-stale-branch"]
    assert stale_findings
    assert any("feature-stale" in finding.detail for finding in stale_findings)


def test_uncommitted_changes_older_than_four_hours_are_reported(tmp_path):
    root, _remote = make_repo(tmp_path)
    task = add_worktree(root, tmp_path / "wt-task", "feature-dirty")
    commit_file(task, "work.txt", "committed\n", "work", NOW - timedelta(hours=2))
    dirty = task / "dirty.txt"
    dirty.write_text("dirty\n", encoding="utf-8")
    old = (NOW - timedelta(hours=5)).timestamp()
    os.utime(dirty, (old, old))

    findings = scan_drift(root, now=NOW, parallel_limit=6)

    matching = [finding for finding in findings if finding.category == "drift-uncommitted"]
    assert len(matching) == 1
    assert "feature-dirty" in matching[0].detail


def test_recent_uncommitted_changes_are_not_reported(tmp_path):
    root, _remote = make_repo(tmp_path)
    task = add_worktree(root, tmp_path / "wt-task", "feature-dirty")
    commit_file(task, "work.txt", "committed\n", "work", NOW - timedelta(hours=2))
    dirty = task / "dirty.txt"
    dirty.write_text("dirty\n", encoding="utf-8")
    recent = (NOW - timedelta(hours=1)).timestamp()
    os.utime(dirty, (recent, recent))

    findings = scan_drift(root, now=NOW, parallel_limit=6)

    assert "drift-uncommitted" not in categories(findings)


def test_nightly_commit_mismatch_with_master_at_start_is_reported(tmp_path):
    root, _remote = make_repo(tmp_path)
    master_at_start = git(root, "rev-parse", "master")
    nightly = add_worktree(root, tmp_path / "wt-nightly", "feature-nightly")
    tested = commit_file(nightly, "nightly.txt", "tested\n", "tested", NOW - timedelta(hours=2))
    state = tmp_path / "state"
    state.mkdir()
    (state / "last-run.json").write_text(json.dumps({
        "commit": tested,
        "master_at_start": master_at_start,
        "started_at": (NOW - timedelta(hours=1)).timestamp(),
    }), encoding="utf-8")

    findings = scan_drift(root, now=NOW, parallel_limit=6, state_dir=state)

    assert "drift-nightly-commit" in categories(findings)


def test_nightly_commit_matching_master_at_start_is_not_reported(tmp_path):
    root, _remote = make_repo(tmp_path)
    master_at_start = git(root, "rev-parse", "master")
    state = tmp_path / "state"
    state.mkdir()
    (state / "last-run.json").write_text(json.dumps({
        "commit": master_at_start,
        "master_at_start": master_at_start,
        "started_at": (NOW - timedelta(hours=1)).timestamp(),
    }), encoding="utf-8")

    findings = scan_drift(root, now=NOW, parallel_limit=6, state_dir=state)

    assert "drift-nightly-commit" not in categories(findings)

"""Technology-neutral gate orchestration (spec 181 R3)."""

import os
from pathlib import Path
import subprocess

from devkit.gate import Verdict, decide, docs_only_path, verify


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, f"git {' '.join(args)}: {proc.stderr}"
    return proc.stdout.strip()


def make_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tester")
    (root / "devkit.toml").write_text(
        """
[project]
master_ref = "master"

[gate]
static_commands = ["test ! -f bad.txt"]
fast_command = "test ! -f fail.txt"
docs_only_patterns = ["docs/**", "*.md"]
docs_only_command = "test ! -f docs-bad.txt"
""",
        encoding="utf-8",
    )
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def test_decide_blocks_when_junit_failures_are_unknown():
    verdict = decide(1, None, lambda ids: ())

    assert not verdict.ok
    assert "JUnit XML" in verdict.reason


def test_docs_patterns_are_project_declared():
    assert docs_only_path("docs/a.md", ("docs/**", "*.md"))
    assert docs_only_path("README.md", ("docs/**", "*.md"))
    assert not docs_only_path("src/a.py", ("docs/**", "*.md"))


def test_verify_runs_configured_commands_in_clean_worktree_and_stamps_tree(tmp_path):
    root = make_repo(tmp_path)

    assert verify(root, "HEAD") == 0

    tree = git(root, "rev-parse", "HEAD^{tree}")
    common = Path(git(root, "rev-parse", "--git-common-dir"))
    if not common.is_absolute():
        common = root / common
    assert (common / "devkit-gate" / "passed" / f"{tree}-v1.json").is_file()


def test_verify_fails_when_project_fast_command_fails(tmp_path):
    root = make_repo(tmp_path)
    (root / "fail.txt").write_text("drill\n", encoding="utf-8")
    git(root, "add", "fail.txt")
    git(root, "commit", "-qm", "add failing condition")

    assert verify(root, "HEAD") == 1


def test_verify_static_failure_blocks_before_test_command(tmp_path):
    root = make_repo(tmp_path)
    (root / "bad.txt").write_text("bad\n", encoding="utf-8")
    git(root, "add", "bad.txt")
    git(root, "commit", "-qm", "add static failure")

    assert verify(root, "HEAD") == 1


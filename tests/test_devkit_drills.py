"""Gate drill discovery, coverage and isolated execution (spec 179 FR-3)."""

import os
from pathlib import Path
import subprocess

from devkit.drills import discover_drills, drill_coverage_findings, run_drill


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, f"git {' '.join(args)}: {proc.stderr}"
    return proc.stdout.strip()


def write_patch(directory: Path, *, filename: str = "trigger.txt", text: str = "drill\n") -> None:
    directory.mkdir(parents=True)
    patch = (
        "diff --git a/" + filename + " b/" + filename + "\n"
        "new file mode 100644\n"
        "index 0000000..3be9c81\n"
        "--- /dev/null\n"
        "+++ b/" + filename + "\n"
        "@@ -0,0 +1 @@\n"
        "+" + text.rstrip("\n") + "\n"
    )
    (directory / "change.patch").write_text(patch, encoding="utf-8")


def make_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tester")
    (root / ".devkit" / "drills").mkdir(parents=True)
    (root / ".devkit" / "gates.toml").write_text("[[gate]]\nname = \"example\"\n", encoding="utf-8")
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    return root


def commit_drills(root: Path) -> None:
    git(root, "add", ".devkit")
    git(root, "commit", "-q", "--allow-empty", "-m", "drills")


def test_gate_without_drill_is_reported_as_uncovered(tmp_path):
    root = make_repo(tmp_path)
    commit_drills(root)

    findings = drill_coverage_findings(root)

    assert len(findings) == 1
    assert findings[0].category == "drill-missing"
    assert "example" in findings[0].detail


def test_drill_effective_when_patch_makes_target_command_fail_and_worktree_is_removed(tmp_path):
    root = make_repo(tmp_path)
    drill_dir = root / ".devkit" / "drills" / "example-drill"
    write_patch(drill_dir)
    (drill_dir / "drill.toml").write_text(
        'command = "test ! -f trigger.txt"\ngate = "example"\ntimeout_seconds = 5\n',
        encoding="utf-8",
    )
    commit_drills(root)
    before = set(git(root, "worktree", "list", "--porcelain").splitlines())

    drill = discover_drills(root)[0]
    result = run_drill(root, drill)

    assert result.status == "effective"
    assert result.returncode != 0
    after = set(git(root, "worktree", "list", "--porcelain").splitlines())
    assert before == after


def test_drill_ineffective_when_target_command_passes_despite_patch(tmp_path):
    root = make_repo(tmp_path)
    drill_dir = root / ".devkit" / "drills" / "example-drill"
    write_patch(drill_dir, filename="unrelated.txt")
    (drill_dir / "drill.toml").write_text(
        'command = "test ! -f trigger.txt"\ngate = "example"\n',
        encoding="utf-8",
    )
    commit_drills(root)

    result = run_drill(root, discover_drills(root)[0])

    assert result.status == "ineffective"
    assert result.returncode == 0


def test_drill_patches_are_applied_to_the_temporary_index(tmp_path):
    root = make_repo(tmp_path)
    drill_dir = root / ".devkit" / "drills" / "example-drill"
    write_patch(drill_dir)
    (drill_dir / "drill.toml").write_text(
        'command = "! git diff --cached --name-only | grep -q trigger.txt"\ngate = "example"\n',
        encoding="utf-8",
    )
    commit_drills(root)

    result = run_drill(root, discover_drills(root)[0])

    assert result.status == "effective"


def test_drill_patch_apply_failure_is_an_error_result(tmp_path):
    root = make_repo(tmp_path)
    drill_dir = root / ".devkit" / "drills" / "bad-patch"
    drill_dir.mkdir(parents=True)
    (drill_dir / "change.patch").write_text("not a patch\n", encoding="utf-8")
    (drill_dir / "drill.toml").write_text('command = "false"\ngate = "example"\n', encoding="utf-8")
    commit_drills(root)

    result = run_drill(root, discover_drills(root)[0])

    assert result.status == "error"
    assert "patch" in result.output.lower() or "apply" in result.output.lower()

def test_drill_setup_command_runs_before_target_command(tmp_path):
    root = make_repo(tmp_path)
    drill_dir = root / ".devkit" / "drills" / "example-drill"
    write_patch(drill_dir, filename="setup.py", text="from pathlib import Path; Path('made').write_text('x')\n")
    (drill_dir / "drill.toml").write_text(
        'setup = "python3 setup.py"\ncommand = "test ! -f made"\ngate = "example"\n',
        encoding="utf-8",
    )
    commit_drills(root)

    result = run_drill(root, discover_drills(root)[0])

    assert result.status == "effective"

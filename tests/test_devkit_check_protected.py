"""spec 175 FR-1 AC-1/AC-2：受保护文件防放宽、红线测试防削弱。"""
from __future__ import annotations

import json
import subprocess
import textwrap
from pathlib import Path

import pytest

from devkit import check_protected as cp

MANIFEST = """
[[protect]]
globs = ["scripts/demo_baseline.json"]
loosen = "added"
format = "json"

[[protect]]
globs = ["scripts/gauge_baseline.json"]
loosen = "added"
format = "json"
fields = ["files"]

[[protect]]
globs = ["waivers.txt"]
loosen = "added"
format = "lines"

[[protect]]
globs = ["scripts/gitleaks_baseline.json"]
loosen = "added"
format = "json"

[[protect]]
globs = [".devkit/protected.toml"]
loosen = "removed"
format = "lines"
"""


def git(root: Path, *args: str) -> str:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, f"git {' '.join(args)}: {proc.stderr}"
    return proc.stdout.strip()


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tester")
    write(root, ".devkit/protected.toml", MANIFEST)
    write(root, "devkit.toml", '[protected]\ndynamic_files_command = "sh scripts/list_redline.sh {base}"\n')
    write(root, "scripts/list_redline.sh", """#!/bin/sh
base="$1"
{
  git grep -l 'pytest[.]mark[.]redline' -- tests/ 2>/dev/null || true
  if [ -n "$base" ]; then
    git grep -l 'pytest[.]mark[.]redline' "$base" -- tests/ 2>/dev/null | sed "s/^$base://" || true
  fi
} | sort -u
""")
    write(root, "scripts/demo_baseline.json", json.dumps({
        "entries": [{"path": "a", "writer": "w1"}, {"path": "b", "writer": "w2"}],
        "schema": "v1",
    }, indent=2))
    write(root, "scripts/gauge_baseline.json", json.dumps({
        "schema_version": 1,
        "files": {"x.py": 3, "y.py": 5},
    }, indent=2))
    write(root, "waivers.txt", "# comment\nfirst-waiver\nsecond-waiver\n")
    write(root, "tests/test_redline_demo.py", textwrap.dedent(
        """
        import pytest

        @pytest.mark.redline(7)
        def test_unknown_is_not_zero():
            assert evaluate() is None
            assert evaluate() != 0
        """
    ).lstrip())
    git(root, "add", "-A")
    git(root, "commit", "-qm", "base")
    git(root, "checkout", "-qb", "feature")
    return root


def violations_for(root: Path) -> list[str]:
    """Effective violations as the CLI reports them: raw diff minus approval-trailer coverage."""
    return cp.evaluate(root).effective_violations


def commit_all(root: Path, message: str) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)


# ---- AC-1 added 方向：基线放宽 ----

def test_unchanged_branch_passes(repo: Path):
    assert violations_for(repo) == []


def test_tightening_set_entries_passes(repo: Path):
    write(repo, "scripts/demo_baseline.json", json.dumps({
        "entries": [{"path": "a", "writer": "w1"}],
        "schema": "v1",
    }, indent=2))
    assert violations_for(repo) == []


def test_loosening_new_set_entry_fails(repo: Path):
    write(repo, "scripts/demo_baseline.json", json.dumps({
        "entries": [{"path": "a", "writer": "w1"}, {"path": "b", "writer": "w2"}, {"path": "c", "writer": "w3"}],
        "schema": "v1",
    }, indent=2))
    violations = violations_for(repo)
    assert len(violations) == 1
    assert "新增条目" in violations[0] and "demo_baseline" in violations[0]


def test_gauge_increase_fails_decrease_passes(repo: Path):
    write(repo, "scripts/gauge_baseline.json", json.dumps({
        "schema_version": 1,
        "files": {"x.py": 4, "y.py": 5},
    }, indent=2))
    assert any("计量项变大" in v for v in violations_for(repo))
    write(repo, "scripts/gauge_baseline.json", json.dumps({
        "schema_version": 1,
        "files": {"x.py": 2, "y.py": 5},
    }, indent=2))
    assert violations_for(repo) == []
    write(repo, "scripts/gauge_baseline.json", json.dumps({
        "schema_version": 1,
        "files": {"x.py": 3},
    }, indent=2))
    assert violations_for(repo) == []


def test_new_gauge_key_fails(repo: Path):
    write(repo, "scripts/gauge_baseline.json", json.dumps({
        "schema_version": 1,
        "files": {"x.py": 3, "y.py": 5, "z.py": 1},
    }, indent=2))
    assert any("新增计量项" in v for v in violations_for(repo))


def test_approval_trailer_allows_loosening(repo: Path):
    write(repo, "scripts/demo_baseline.json", json.dumps({
        "entries": [{"path": "a", "writer": "w1"}, {"path": "b", "writer": "w2"}, {"path": "c", "writer": "w3"}],
        "schema": "v1",
    }, indent=2))
    commit_all(repo, "loosen baseline\n\nProtected-Change-Approved: 用户确认新增豁免（测试）")
    assert violations_for(repo) == []


def test_committed_loosening_without_trailer_fails(repo: Path):
    """放宽即使已经提交进分支，没有批准标记照样失败。"""
    write(repo, "scripts/demo_baseline.json", json.dumps({
        "entries": [{"path": "a", "writer": "w1"}, {"path": "b", "writer": "w2"}, {"path": "c", "writer": "w3"}],
        "schema": "v1",
    }, indent=2))
    commit_all(repo, "loosen baseline without approval")
    assert violations_for(repo) != []


def test_pure_reorder_passes(repo: Path):
    write(repo, "scripts/demo_baseline.json", json.dumps({
        "entries": [{"path": "b", "writer": "w2"}, {"path": "a", "writer": "w1"}],
        "schema": "v1",
    }, indent=2))
    write(repo, "waivers.txt", "# comment\nsecond-waiver\nfirst-waiver\n")
    assert violations_for(repo) == []


def test_pure_formatting_passes(repo: Path):
    write(repo, "waivers.txt", "# comment\n\nfirst-waiver  \nsecond-waiver\n\n")
    assert violations_for(repo) == []


def test_added_line_in_lines_file_fails(repo: Path):
    write(repo, "waivers.txt", "# comment\nfirst-waiver\nsecond-waiver\nthird-waiver\n")
    violations = violations_for(repo)
    assert len(violations) == 1 and "third-waiver" in violations[0]


def test_unregistered_baseline_fails(repo: Path):
    write(repo, "scripts/sneaky_baseline.json", "{}")
    violations = violations_for(repo)
    assert any("未登记" in v and "sneaky_baseline" in v for v in violations)


def test_new_registered_baseline_passes(repo: Path):
    write(repo, "scripts/gitleaks_baseline.json", "[]")
    assert violations_for(repo) == []


def test_deleting_protected_file_fails(repo: Path):
    (repo / "scripts/demo_baseline.json").unlink()
    violations = violations_for(repo)
    assert any("文件被删除" in v for v in violations)


def test_metadata_field_change_is_not_loosening(repo: Path):
    """被 fields 排除的元数据字段（schema_version）变化不参与比较。"""
    write(repo, "scripts/gauge_baseline.json", json.dumps({
        "schema_version": 2,
        "files": {"x.py": 3, "y.py": 5},
    }, indent=2))
    assert violations_for(repo) == []


# ---- AC-1 removed 方向（清单自身的削弱）----

def test_removed_direction_catches_line_removal(repo: Path):
    write(repo, ".devkit/protected.toml", MANIFEST.replace('format = "lines"\n\n[[protect]]\nglobs = ["scripts/gitleaks_baseline.json"]', 'format = "json"\n\n[[protect]]\nglobs = ["scripts/gitleaks_baseline.json"]', 1))
    violations = violations_for(repo)
    assert any("protected.toml" in v and "删除条目" in v for v in violations)


def test_removed_direction_allows_pure_addition(repo: Path):
    write(repo, ".devkit/protected.toml", MANIFEST + "\n# extra comment-free line\n")
    violations = violations_for(repo)
    assert not any("protected.toml" in v for v in violations)


# ---- AC-2 红线测试防削弱 ----

def test_redline_delete_function_fails(repo: Path):
    write(repo, "tests/test_redline_demo.py", "import pytest\n")
    violations = violations_for(repo)
    assert any("红线测试" in v and "删除条目" in v for v in violations)


def test_redline_delete_assertion_fails(repo: Path):
    write(repo, "tests/test_redline_demo.py", textwrap.dedent(
        """
        import pytest

        @pytest.mark.redline(7)
        def test_unknown_is_not_zero():
            assert evaluate() is None
        """
    ).lstrip())
    violations = violations_for(repo)
    assert any("红线测试" in v for v in violations)


def test_redline_add_assertion_passes(repo: Path):
    write(repo, "tests/test_redline_demo.py", textwrap.dedent(
        """
        import pytest

        @pytest.mark.redline(7)
        def test_unknown_is_not_zero():
            assert evaluate() is None
            assert evaluate() != 0
            assert evaluate() != ""
        """
    ).lstrip())
    assert violations_for(repo) == []


def test_redline_delete_file_fails(repo: Path):
    (repo / "tests/test_redline_demo.py").unlink()
    violations = violations_for(repo)
    assert any("红线测试" in v and "文件被删除" in v for v in violations)


def test_redline_removing_decorator_is_caught(repo: Path):
    """删掉 redline 标记本身 = 删行，保护不会因为文件不再带标记而消失。"""
    write(repo, "tests/test_redline_demo.py", textwrap.dedent(
        """
        import pytest

        def test_unknown_is_not_zero():
            assert evaluate() is None
            assert evaluate() != 0
        """
    ).lstrip())
    violations = violations_for(repo)
    assert any("红线测试" in v and "redline" in v for v in violations)


def test_redline_new_file_passes(repo: Path):
    write(repo, "tests/test_redline_new.py", textwrap.dedent(
        """
        import pytest

        @pytest.mark.redline(1)
        def test_brand_new():
            assert True
        """
    ).lstrip())
    assert violations_for(repo) == []


def test_redline_weakening_with_trailer_passes(repo: Path):
    write(repo, "tests/test_redline_demo.py", "import pytest\n")
    commit_all(repo, "drop redline test\n\nProtected-Change-Approved: 被测功能随 ADR-XXX 移除（测试）")
    assert violations_for(repo) == []


def test_redline_comment_changes_pass(repo: Path):
    write(repo, "tests/test_redline_demo.py", textwrap.dedent(
        """
        import pytest

        # 未知值不得当零
        @pytest.mark.redline(7)
        def test_unknown_is_not_zero():
            # 两条断言
            assert evaluate() is None
            assert evaluate() != 0
        """
    ).lstrip())
    assert violations_for(repo) == []


# ---- 清单/解析健壮性 ----

def test_extract_lines_drops_comments_and_blank_lines():
    items = cp.extract_lines("# c\n\n  real-line  \n#another\n")
    assert list(items.elements()) == [("$line", "real-line")]


def test_flatten_json_top_level_list():
    items = cp.flatten_json([{"a": 1}, {"a": 1}, {"b": 2}])
    assert items["set"][("$[]", '{"a":1}')] == 2
    assert items["set"][("$[]", '{"b":2}')] == 1


def test_missing_configured_remote_ref_falls_back_to_local_master(repo: Path):
    write(repo, "devkit.toml", '[project]\nremote_ref = "missing-remote/master"\nmaster_ref = "master"\n[protected]\ndynamic_files_command = "sh scripts/list_redline.sh {base}"\n')

    violations, base = cp.check_protected(repo)

    assert violations == []
    assert base == git(repo, "merge-base", "HEAD", "master")


def test_merge_base_missing_fails_closed(repo: Path):
    subprocess.run(["git", "branch", "-D", "master"], cwd=repo, capture_output=True)
    with pytest.raises(cp.ProtectedError):
        cp.check_protected(repo)

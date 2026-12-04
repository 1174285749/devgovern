"""Kernel boundary scan keeps project/stack words out of devkit."""

from pathlib import Path

from devkit.boundary import boundary_violations


def test_current_kernel_has_no_forbidden_project_or_stack_words():
    assert boundary_violations(Path.cwd()) == []


def test_boundary_scanner_reports_inserted_project_word(tmp_path):
    kernel = tmp_path / "devkit"
    kernel.mkdir()
    (kernel / "x.py").write_text('NAME = "AuditCore"\n', encoding="utf-8")

    violations = boundary_violations(tmp_path, kernel_dir=tmp_path / "devkit")

    assert len(violations) == 1
    assert "内核边界词" in violations[0]

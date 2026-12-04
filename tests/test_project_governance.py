"""Tests for devgovern's own project-side governance adapters."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_redline_suite_contains_secret_scan_contracts():
    text = (ROOT / "tests" / "test_devkit_gitleaks_scan.py").read_text(encoding="utf-8")

    assert text.count('pytest.mark.redline("R9")') >= 6


def test_project_static_checker_script_compiles():
    result = subprocess.run(
        [sys.executable, "-m", "py_compile", "scripts/project_static_checks.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_write_registry_covers_current_kernel_writers():
    result = subprocess.run(
        [sys.executable, "scripts/check_writes.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_docs_contract_is_currently_green():
    result = subprocess.run(
        [sys.executable, "scripts/check_docs.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr

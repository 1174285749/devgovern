"""Expiry scanning for known failures, compatibility layers and temporary approvals."""

from datetime import datetime, timezone

from devkit.expiry import (
    compat_expiry_findings,
    known_failure_expiry_findings,
    validate_known_failures,
)


def test_known_failure_entries_must_carry_expires_date(tmp_path):
    path = tmp_path / "known_failures.txt"
    path.write_text(
        "# nodeid — known-failure: reason\n"
        "tests/test_a.py::test_ok — external incident expires=2027-01-01\n",
        encoding="utf-8",
    )

    assert validate_known_failures(path) == []

    path.write_text(
        "tests/test_a.py::test_missing — external incident\n",
        encoding="utf-8",
    )
    violations = validate_known_failures(path)
    assert len(violations) == 1
    assert "expires=" in violations[0]
    assert "test_missing" in violations[0]


def test_known_failure_expired_entries_are_findings_but_not_format_errors(tmp_path):
    path = tmp_path / "known_failures.txt"
    path.write_text(
        "tests/test_a.py::test_old — incident expires=2026-01-01\n"
        "tests/test_a.py::test_today — incident expires=2026-02-02\n"
        "tests/test_a.py::test_future — incident expires=2027-01-01\n",
        encoding="utf-8",
    )
    now = datetime(2026, 2, 2, 12, tzinfo=timezone.utc)

    findings = known_failure_expiry_findings(path, now=now)

    assert len(findings) == 1
    assert "test_old" in findings[0].detail
    assert validate_known_failures(path) == []


def test_compat_until_comments_expire_and_keep_reason(tmp_path):
    source = tmp_path / "src" / "example"
    source.mkdir(parents=True)
    (source / "old.py").write_text(
        "# compat-until: 2026-01-01 旧导入路径，等调用方迁移\n"
        "x = 1\n",
        encoding="utf-8",
    )
    (source / "new.py").write_text(
        "# compat-until: 2027-01-01 未到期\n"
        "y = 1\n",
        encoding="utf-8",
    )
    now = datetime(2026, 2, 1, tzinfo=timezone.utc)

    findings = compat_expiry_findings(tmp_path, now=now)

    assert len(findings) == 1
    assert "src/example/old.py" in findings[0].detail
    assert "旧导入路径" in findings[0].detail

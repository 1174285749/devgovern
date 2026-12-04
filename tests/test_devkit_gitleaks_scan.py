"""R9 密钥扫描——假密钥夹具证明扫描会拦截，基线能抑制存量。

夹具密钥（FAKE_KEY，AKIA 前缀纯测试串）（不是任何真实账户的密钥），
选用它是因为实测 gitleaks 8.30.1 默认规则 aws-access-token 稳定检出，
AWS 文档示例串被 gitleaks 官方排除、不可用作夹具；字面量分段书写以免扫描器自伤。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from devkit import gitleaks_scan as scan

SCRIPT = Path(__file__).resolve().parents[1] / "devkit" / "gitleaks_scan.py"
FAKE_KEY = "AKIA" "BCDEFGHIJKLMNOPQ"


@pytest.fixture(scope="module")
def binary() -> Path:
    try:
        return scan.ensure_binary(Path(__file__).resolve().parents[1])
    except scan.GitleaksError as exc:
        pytest.fail(f"无法取得固定版本 gitleaks {scan.PINNED_VERSION}（R9 扫描不可用）：{exc}")


def git(root: Path, *args: str) -> None:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, f"git {' '.join(args)}: {proc.stderr}"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "master")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "tester")
    (root / "clean.py").write_text("x = 1\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    return root


@pytest.mark.redline("R9")
def test_binary_is_pinned_version(binary: Path):
    assert scan.binary_version(binary) == scan.PINNED_VERSION


@pytest.mark.redline("R9")
def test_staged_fake_secret_is_blocked(repo: Path, binary: Path):
    (repo / "leak.py").write_text(f'key = "{FAKE_KEY}"\n', encoding="utf-8")
    git(repo, "add", "leak.py")
    rc = scan.run_scan(repo, mode="staged", baseline=None, log_opts=None, report=None)
    assert rc == 1


@pytest.mark.redline("R9")
def test_staged_clean_content_passes(repo: Path, binary: Path):
    (repo / "clean2.py").write_text("y = 2\n", encoding="utf-8")
    git(repo, "add", "clean2.py")
    rc = scan.run_scan(repo, mode="staged", baseline=None, log_opts=None, report=None)
    assert rc == 0


@pytest.mark.redline("R9")
def test_detect_finds_committed_secret_and_baseline_suppresses(repo: Path, binary: Path, tmp_path: Path):
    (repo / "leak.py").write_text(f'key = "{FAKE_KEY}"\n', encoding="utf-8")
    git(repo, "add", "leak.py")
    git(repo, "commit", "-qm", "add leak")
    report = tmp_path / "report.json"
    rc = scan.run_scan(repo, mode="detect", baseline=None, log_opts=None, report=report)
    assert rc == 1
    findings = scan.read_findings(report)
    assert findings, "detect 应在报告中写出发现"
    for finding in findings:
        assert finding["Secret"] == "REDACTED", "报告不得含密钥原文（密钥不进产物）"
        assert FAKE_KEY not in json.dumps(finding)
    # 把这次扫描的 redacted 报告当基线，再扫必须干净
    rc_with_baseline = scan.run_scan(repo, mode="detect", baseline=report, log_opts=None, report=None)
    assert rc_with_baseline == 0


@pytest.mark.redline("R9")
def test_scan_output_never_contains_secret(repo: Path, binary: Path):
    """扫描输出（stdout/stderr）任何时候都不得出现密钥原文。"""
    (repo / "leak.py").write_text(f'key = "{FAKE_KEY}"\n', encoding="utf-8")
    git(repo, "add", "leak.py")
    proc = subprocess.run([sys.executable, str(SCRIPT), "staged", "--root", str(repo)],
                          capture_output=True, text=True)
    assert proc.returncode == 1
    assert FAKE_KEY not in proc.stdout
    assert FAKE_KEY not in proc.stderr


@pytest.mark.redline("R9")
def test_missing_binary_fails_closed(repo: Path, monkeypatch, tmp_path: Path):
    """二进制不可得时退出码 2（环境失败），不得静默放行。"""
    monkeypatch.setenv("GITLEAKS", str(tmp_path / "nonexistent-gitleaks"))
    monkeypatch.setattr(scan, "download_pinned", lambda dest: (_ for _ in ()).throw(
        scan.GitleaksError("模拟离线")))
    monkeypatch.setattr(scan.shutil, "which", lambda name: None)
    rc = scan.run_scan(repo, mode="staged", baseline=None, log_opts=None, report=None)
    assert rc == 2

"""CLI contract for the mise-based development toolchain."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "devkit" / "dev_toolchain.py"
MISE_TOML = ROOT / "mise.toml"


def isolated_env(tmp_path: Path) -> dict[str, str]:
    env = os.environ.copy()
    home = tmp_path / "home"
    bin_dir = tmp_path / "bin"
    home.mkdir()
    bin_dir.mkdir()
    env["HOME"] = str(home)
    env["PATH"] = str(bin_dir)
    return env


def run_cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=ROOT,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def test_missing_mise_fails_with_exactly_one_install_hint(tmp_path):
    result = run_cli(["check"], isolated_env(tmp_path))

    assert result.returncode == 2
    lines = (result.stdout + result.stderr).strip().splitlines()
    assert len(lines) == 1
    assert "缺少 mise" in lines[0]
    assert "MISE_VERSION=v2026.11.12" in lines[0]


def test_install_and_tool_run_are_delegated_to_mise(tmp_path):
    env = isolated_env(tmp_path)
    log = tmp_path / "mise-args.log"
    fake_mise = Path(env["PATH"]) / "mise"
    fake_mise.write_text(
        "#!/bin/sh\nprintf '%%s\\n' \"$*\" > '%s'\n" % log,
        encoding="utf-8",
    )
    fake_mise.chmod(0o755)

    install = run_cli(["install"], env)
    assert install.returncode == 0
    assert log.read_text(encoding="utf-8").strip() == "install"

    run = run_cli(["run", "jscpd", "--", "--version"], env)
    assert run.returncode == 0
    assert log.read_text(encoding="utf-8").strip() == "exec -- jscpd --version"


def test_mise_toml_pins_supported_tool_versions():
    data = tomllib.loads(MISE_TOML.read_text(encoding="utf-8"))

    assert data["tools"] == {
        "python": "3.11.15",
        "node": "22.23.5",
        "npm:jscpd": "5.4.3",
        "lychee": "0.24.2",
        "npm:markdownlint-cli2": "0.24.2",
        "github:boyter/scc": "4.1.0",
        "npm:rulesync": "43.12.0",
        "gitleaks": "8.30.1",
    }

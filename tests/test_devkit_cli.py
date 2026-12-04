"""Basic CLI contract for the technology-neutral kernel."""

from pathlib import Path
import subprocess

from devkit.cli import main


def test_init_writes_config_and_doctor_reports_missing_commands(tmp_path, capsys):
    assert main(["--root", str(tmp_path), "init"]) == 0
    assert (tmp_path / "devkit.toml").is_file()
    assert main(["--root", str(tmp_path), "doctor"]) == 1
    assert "commands.check" in capsys.readouterr().out


def test_status_uses_project_config(tmp_path):
    (tmp_path / "devkit.toml").write_text('[project]\nname="x"\n[commands]\ncheck="true"\nredline="true"\nfull="true"\n', encoding="utf-8")
    (tmp_path / "devkit").mkdir()
    assert main(["--root", str(tmp_path), "status"]) == 0


def test_upgrade_is_explicit_about_external_distribution(tmp_path, capsys):
    assert main(["--root", str(tmp_path), "upgrade"]) == 0
    assert "独立仓库" in capsys.readouterr().out


def _git(root: Path, *args: str) -> None:
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_gate_uses_cli_root_not_process_cwd(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    elsewhere = tmp_path / "elsewhere"
    repo.mkdir()
    elsewhere.mkdir()
    _git(repo, "init", "-q", "-b", "master")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "tester")
    (repo / "devkit.toml").write_text(
        '[project]\nmaster_ref="master"\n[gate]\nfast_command="true"\n',
        encoding="utf-8",
    )
    (repo / "base.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    monkeypatch.chdir(elsewhere)

    assert main(["--root", str(repo), "gate", "verify", "HEAD"]) == 0

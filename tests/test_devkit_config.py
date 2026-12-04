"""Technology-neutral devkit.toml loading."""

import pytest

from devkit.config import ConfigError, load_config


def test_missing_config_is_empty_unless_required(tmp_path):
    assert load_config(tmp_path).data == {}
    with pytest.raises(ConfigError, match="devkit init"):
        load_config(tmp_path, required=True)


def test_config_reads_project_values_and_types(tmp_path):
    (tmp_path / "devkit.toml").write_text(
        """
[project]
name = "example"
master_ref = "main"
parallel_limit_default = 3

[commands]
check = "make check"

[expiry]
scan_roots = ["src", "tests"]
""",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path, required=True)
    assert cfg.require_string("project.name") == "example"
    assert cfg.require_string("project.master_ref") == "main"
    assert cfg.integer("project.parallel_limit_default", 6) == 3
    assert cfg.require_string("commands.check") == "make check"
    assert cfg.strings("expiry.scan_roots") == ("src", "tests")


def test_config_rejects_wrong_type(tmp_path):
    (tmp_path / "devkit.toml").write_text('[project]\nparallel_limit_default = "six"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="整数"):
        load_config(tmp_path).integer("project.parallel_limit_default", 6)

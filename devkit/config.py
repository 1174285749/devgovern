"""Project configuration loading for the technology-neutral development kernel.

The kernel only knows that a project declares values in ``devkit.toml``.  It does
not know which language, test runner, package manager or hosted forge the project
uses; those details live in the configuration or in project-side commands.
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

CONFIG_NAME = "devkit.toml"


class ConfigError(ValueError):
    """Raised when devkit.toml is missing required structure or has invalid types."""


def _missing(path: str) -> ConfigError:
    return ConfigError(f"devkit.toml 缺少配置项：{path}")


@dataclass(frozen=True)
class DevkitConfig:
    root: Path
    path: Path
    data: dict[str, Any]

    def get(self, dotted: str, default: Any = None) -> Any:
        value: Any = self.data
        for part in dotted.split("."):
            if not isinstance(value, dict) or part not in value:
                return default
            value = value[part]
        return value

    def require(self, dotted: str) -> Any:
        value = self.get(dotted, None)
        if value is None:
            raise _missing(dotted)
        return value

    def string(self, dotted: str, default: str | None = None) -> str | None:
        value = self.get(dotted, default)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ConfigError(f"devkit.toml 配置 {dotted} 必须是字符串")
        return value

    def require_string(self, dotted: str) -> str:
        value = self.string(dotted)
        if value is None or not value:
            raise _missing(dotted)
        return value

    def integer(self, dotted: str, default: int) -> int:
        value = self.get(dotted, default)
        if not isinstance(value, int) or isinstance(value, bool):
            raise ConfigError(f"devkit.toml 配置 {dotted} 必须是整数")
        return value

    def number(self, dotted: str, default: float) -> float:
        value = self.get(dotted, default)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ConfigError(f"devkit.toml 配置 {dotted} 必须是数字")
        return float(value)

    def strings(self, dotted: str, default: tuple[str, ...] = ()) -> tuple[str, ...]:
        value = self.get(dotted, list(default))
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ConfigError(f"devkit.toml 配置 {dotted} 必须是字符串数组")
        return tuple(value)

    def table(self, dotted: str) -> dict[str, Any]:
        value = self.get(dotted, {})
        if not isinstance(value, dict):
            raise ConfigError(f"devkit.toml 配置 {dotted} 必须是表")
        return value

    def path_value(self, dotted: str, default: str | None = None) -> Path | None:
        raw = self.string(dotted, default)
        if not raw:
            return None
        expanded = Path(os.path.expandvars(os.path.expanduser(raw)))
        return expanded if expanded.is_absolute() else self.root / expanded


def load_config(root: Path | str = Path.cwd(), *, required: bool = False) -> DevkitConfig:
    root_path = Path(root).resolve()
    path = root_path / CONFIG_NAME
    if not path.is_file():
        if required:
            raise ConfigError(f"缺少 {CONFIG_NAME}；先运行 devkit init 或 devkit adopt")
        return DevkitConfig(root_path, path, {})
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"无法读取 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} 顶层必须是 TOML 表")
    return DevkitConfig(root_path, path, data)


def config_or_default(root: Path | str | None = None) -> DevkitConfig:
    return load_config(Path(root or Path.cwd()))

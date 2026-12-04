#!/usr/bin/env python3
"""Ratchet the repository's write-operation registry."""
from __future__ import annotations
from check_common import check_result

import ast
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / ".devkit" / "write-registry.toml"
WRITE_METHODS = {"write_text", "write_bytes", "mkdir", "symlink_to", "unlink", "chmod"}
WRITE_HELPERS = {"mkdtemp", "NamedTemporaryFile", "move", "rmtree", "copytree"}


def _open_write(node: ast.Call) -> bool:
    if not (isinstance(node.func, ast.Name) and node.func.id == "open") and not (
        isinstance(node.func, ast.Attribute) and node.func.attr == "open"
    ):
        return False
    if len(node.args) < 2 or not isinstance(node.args[1], ast.Constant) or not isinstance(node.args[1].value, str):
        return False
    return any(flag in node.args[1].value for flag in "wax+")


def contains_write_operation(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in WRITE_METHODS | WRITE_HELPERS:
            return True
        if _open_write(node):
            return True
    return False


def writer_files(root: Path) -> tuple[str, ...]:
    files: list[str] = []
    for directory in ("devkit", "scripts"):
        base = root / directory
        if not base.is_dir():
            continue
        for path in sorted(base.glob("*.py")):
            if contains_write_operation(path):
                files.append(path.relative_to(root).as_posix())
    return tuple(files)


def load_registry(path: Path) -> tuple[dict[str, list[str]], list[str]]:
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return {}, [f"写入登记表不可读：{exc}"]
    entries = document.get("writer")
    if not isinstance(entries, list):
        return {}, ["写入登记表缺少 [[writer]] 数组"]
    registry: dict[str, list[str]] = {}
    problems: list[str] = []
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            problems.append(f"writer[{index}] 必须是表")
            continue
        path_value = entry.get("path")
        targets = entry.get("targets")
        if not isinstance(path_value, str) or not path_value:
            problems.append(f"writer[{index}] 缺少 path")
            continue
        if path_value in registry:
            problems.append(f"writer[{index}] 重复登记 {path_value}")
        if not isinstance(targets, list) or not targets or not all(isinstance(item, str) and item for item in targets):
            problems.append(f"writer[{index}] {path_value} 必须声明非空 targets")
            targets = []
        registry[path_value] = list(targets or [])
    return registry, problems


def violations(root: Path = ROOT) -> list[str]:
    registry, problems = load_registry(root / ".devkit" / "write-registry.toml")
    actual = set(writer_files(root))
    registered = set(registry)
    for path in sorted(actual - registered):
        problems.append(f"新增写入操作未登记：{path}")
    for path in sorted(registered - actual):
        problems.append(f"登记表含已无直接写入操作的文件：{path}")
    for path in sorted(registered):
        if not (root / path).is_file():
            problems.append(f"登记表路径不存在：{path}")
    return problems


def main() -> int:
    return check_result("写入登记检查", violations(ROOT), f"写入登记检查通过（{len(writer_files(ROOT))} 个写入文件）")


if __name__ == "__main__":
    sys.exit(main())

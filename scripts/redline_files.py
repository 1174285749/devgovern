#!/usr/bin/env python3
"""List test files carrying direct pytest.mark.redline decorators, now or at a base commit."""
from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _redline_decorator(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr != "redline":
        return False
    mark = func.value
    return (
        isinstance(mark, ast.Attribute)
        and mark.attr == "mark"
        and isinstance(mark.value, ast.Name)
        and mark.value.id == "pytest"
    )


def text_carries_redline_mark(text: str) -> bool:
    if "pytest.mark.redline" not in text:
        return False
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return True
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
            _redline_decorator(decorator) for decorator in node.decorator_list
        ):
            return True
    return False


def redline_files(root: Path, base: str | None = None) -> tuple[str, ...]:
    candidates: set[str] = set()
    tests = root / "tests"
    if tests.is_dir():
        for path in sorted(tests.rglob("*.py")):
            try:
                if text_carries_redline_mark(path.read_text(encoding="utf-8")):
                    candidates.add(path.relative_to(root).as_posix())
            except OSError:
                continue
    if base:
        proc = subprocess.run(
            ["git", "grep", "-l", "pytest.mark.redline", base, "--", "tests/"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode in (0, 1):
            prefix = f"{base}:"
            for line in proc.stdout.splitlines():
                rel = line[len(prefix):] if line.startswith(prefix) else line
                if not (rel.startswith("tests/") and rel.endswith(".py")):
                    continue
                show = subprocess.run(
                    ["git", "show", f"{base}:{rel}"],
                    cwd=root,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if show.returncode == 0 and text_carries_redline_mark(show.stdout):
                    candidates.add(rel)
    return tuple(sorted(candidates))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base", nargs="?")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    for path in redline_files(args.root.resolve(), args.base or None):
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

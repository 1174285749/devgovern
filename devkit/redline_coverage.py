#!/usr/bin/env python3
"""Fail when any audit redline has no explicitly marked pytest test.

The pytest collection output proves which tests pytest will select with ``-m
redline``; the AST pass attributes those nodeids to direct
``@pytest.mark.redline(<n>)`` decorators.  No separate mapping file is needed or
wanted.
"""
from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

REQUIRED_REDLINES = tuple(range(1, 9))
PENDING: dict[int, str] = {}


@dataclass(frozen=True)
class Coverage:
    by_redline: dict[int, tuple[str, ...]]
    unattributed: tuple[str, ...]
    invalid: tuple[str, ...]


def parse_collection_output(text: str) -> list[str]:
    """Extract pytest nodeids from ``pytest --collect-only -q`` output."""
    nodeids: list[str] = []
    seen: set[str] = set()
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line.startswith("tests/") or "::" not in line:
            continue
        if line not in seen:
            nodeids.append(line)
            seen.add(line)
    return nodeids


def candidate_files(root: Path) -> list[Path]:
    """Test files containing direct redline mark syntax, in deterministic order."""
    tests = root / "tests"
    if not tests.is_dir():
        return []
    return sorted(
        path.relative_to(root)
        for path in tests.rglob("*.py")
        if "pytest.mark.redline" in path.read_text(encoding="utf-8")
    )


def collect_nodeids(root: Path, *, python: str | None = None) -> list[str]:
    candidates = candidate_files(root)
    if not candidates:
        return []
    command = [
        python or sys.executable,
        "-m",
        "pytest",
        "--collect-only",
        "-q",
        "-m",
        "redline",
        *(str(path) for path in candidates),
    ]
    proc = subprocess.run(command, cwd=root, capture_output=True, text=True)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()[-12:]
        raise RuntimeError("pytest redline 收集失败：\n" + "\n".join(detail))
    return parse_collection_output(proc.stdout)


def _pytest_redline_call(node: ast.AST) -> tuple[int, ...] | None:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return None
    func = node.func
    if func.attr != "redline":
        return None
    mark = func.value
    if not (
        isinstance(mark, ast.Attribute)
        and mark.attr == "mark"
        and isinstance(mark.value, ast.Name)
        and mark.value.id == "pytest"
    ):
        return None
    numbers: list[int] = []
    for arg in node.args:
        if isinstance(arg, ast.Constant) and isinstance(arg.value, int) and not isinstance(arg.value, bool):
            numbers.append(arg.value)
        else:
            return ()
    return tuple(numbers)


def _direct_redline_numbers(node: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[int, ...] | None:
    found = False
    malformed = False
    numbers: list[int] = []
    for decorator in node.decorator_list:
        parsed = _pytest_redline_call(decorator)
        if parsed is None:
            continue
        found = True
        malformed = malformed or not parsed
        numbers.extend(parsed)
    if not found:
        return None
    if malformed:
        return ()
    return tuple(dict.fromkeys(numbers))


def marked_tests_in_text(text: str, *, filename: str = "<string>") -> dict[tuple[str, ...], tuple[int, ...]]:
    """Map test qualnames in one source text to direct ``pytest.mark.redline`` arguments."""
    tree = ast.parse(text, filename=filename)
    return _marked_tests_in_tree(tree)


def text_carries_redline_mark(text: str) -> bool:
    """True when the source text has at least one test function with a direct redline decorator.

    String literals that merely mention ``pytest.mark.redline`` (fixtures that generate test
    files, for example) do not count; a file that cannot be parsed is treated as carrying the
    mark when it mentions it, so protection fails closed.
    """
    if "pytest.mark.redline" not in text:
        return False
    try:
        return bool(marked_tests_in_text(text))
    except SyntaxError:
        return True


def marked_tests(path: Path) -> dict[tuple[str, ...], tuple[int, ...]]:
    """Map test qualnames in one file to direct ``pytest.mark.redline`` arguments."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return _marked_tests_in_tree(tree)


def _marked_tests_in_tree(tree: ast.AST) -> dict[tuple[str, ...], tuple[int, ...]]:
    marks: dict[tuple[str, ...], tuple[int, ...]] = {}

    def visit_function(node: ast.FunctionDef | ast.AsyncFunctionDef, prefix: tuple[str, ...] = ()) -> None:
        if not node.name.startswith("test_"):
            return
        numbers = _direct_redline_numbers(node)
        if numbers is not None:
            marks[prefix + (node.name,)] = numbers

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            visit_function(node)
        elif isinstance(node, ast.ClassDef):
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit_function(child, (node.name,))
    return marks


def nodeid_qualname(nodeid: str) -> tuple[Path, tuple[str, ...]]:
    file_part, *qualparts = nodeid.split("::")
    qualname = tuple(part.split("[", 1)[0] for part in qualparts)
    return Path(file_part), qualname


def attribute_coverage(root: Path, nodeids: list[str]) -> Coverage:
    """Attribute collected nodeids to redline numbers declared on the test functions."""
    cache: dict[Path, dict[tuple[str, ...], tuple[int, ...]]] = {}
    selected: dict[int, set[str]] = {number: set() for number in REQUIRED_REDLINES}
    unattributed: list[str] = []
    invalid: list[str] = []
    for nodeid in nodeids:
        relative, qualname = nodeid_qualname(nodeid)
        path = root / relative
        if relative not in cache:
            try:
                cache[relative] = marked_tests(path)
            except (OSError, SyntaxError):
                cache[relative] = {}
        numbers = cache[relative].get(qualname)
        if numbers is None:
            unattributed.append(nodeid)
            continue
        unknown = [number for number in numbers if number not in REQUIRED_REDLINES]
        if not numbers or unknown:
            invalid.append(nodeid)
            continue
        for number in numbers:
            selected[number].add(nodeid)
    return Coverage(
        by_redline={number: tuple(sorted(selected[number])) for number in REQUIRED_REDLINES},
        unattributed=tuple(unattributed),
        invalid=tuple(invalid),
    )


def coverage_for_project(root: Path, *, python: str | None = None) -> Coverage:
    return attribute_coverage(root, collect_nodeids(root, python=python))


def missing_redlines(coverage: Coverage) -> list[int]:
    return [
        number
        for number in REQUIRED_REDLINES
        if number not in PENDING and not coverage.by_redline.get(number)
    ]


def format_report(coverage: Coverage) -> str:
    lines = []
    for number in REQUIRED_REDLINES:
        count = len(coverage.by_redline.get(number, ()))
        if number in PENDING and count == 0:
            lines.append(f"红线 {number}: 待 spec {PENDING[number]} 交付（已登记 PENDING）")
        else:
            lines.append(f"红线 {number}: {count} 个测试")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        coverage = coverage_for_project(root)
    except (OSError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(format_report(coverage))
    missing = missing_redlines(coverage)
    failed = False
    if missing:
        print("缺少红线测试标记：" + "、".join(f"红线 {number}" for number in missing), file=sys.stderr)
        failed = True
    if coverage.unattributed:
        preview = "\n  ".join(coverage.unattributed[:10])
        print("以下用例被 -m redline 选中，但没有可归属的直接 pytest.mark.redline 装饰器：\n  " + preview,
              file=sys.stderr)
        failed = True
    if coverage.invalid:
        preview = "\n  ".join(coverage.invalid[:10])
        print("以下用例的 redline 标记为空或编号超出 1–8：\n  " + preview, file=sys.stderr)
        failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

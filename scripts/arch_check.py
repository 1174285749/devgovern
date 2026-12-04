#!/usr/bin/env python3
"""Project-side architecture check for the devgovern repository."""
from __future__ import annotations
from check_common import check_result

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def import_modules(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.append(node.module)
    return tuple(dict.fromkeys(modules))


def kernel_import_violations(root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted((root / "devkit").glob("*.py")):
        for module in import_modules(path):
            top = module.split(".", 1)[0]
            if top == "devkit" or top in sys.stdlib_module_names:
                continue
            problems.append(f"{path.relative_to(root)}: 内核导入非标准库/非内核模块 {module}")
    return problems


def kernel_dependency_graph(root: Path) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}
    for path in sorted((root / "devkit").glob("*.py")):
        module = path.stem
        deps: set[str] = set()
        for imported in import_modules(path):
            if imported == "devkit":
                continue
            if imported.startswith("devkit."):
                dep = imported.split(".", 2)[1]
                if dep != module:
                    deps.add(dep)
        graph[module] = deps
    return graph


def dependency_cycles(graph: dict[str, set[str]]) -> list[str]:
    cycles: set[frozenset[str]] = set()
    for start in graph:
        stack: list[str] = []
        seen: set[str] = set()

        def visit(node: str) -> None:
            if node in stack:
                cycles.add(frozenset(stack[stack.index(node):] + [node]))
                return
            if node in seen:
                return
            seen.add(node)
            stack.append(node)
            for dep in graph.get(node, ()):
                if dep in graph:
                    visit(dep)
            stack.pop()

        visit(start)
    return sorted(" -> ".join(sorted(cycle)) for cycle in cycles)


def violations(root: Path = ROOT) -> list[str]:
    problems = kernel_import_violations(root)
    for cycle in dependency_cycles(kernel_dependency_graph(root)):
        problems.append(f"内核模块依赖环：{cycle}")
    return problems


def main() -> int:
    return check_result("架构检查", violations(ROOT), "架构检查通过：内核只依赖标准库且无模块环")


if __name__ == "__main__":
    raise SystemExit(main())

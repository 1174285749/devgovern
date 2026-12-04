"""Kernel boundary check: project- or stack-specific words must stay outside devkit/."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config


def _join(parts: tuple[str, ...]) -> str:
    return "".join(parts)


# Terms are assembled so the checker does not trip over its own word list.
BUILTIN_TERMS = tuple(_join(parts) for parts in (
    ("py", "test"),
    ("python", " -m"),
    ("ser", "ver/"),
    ("Audit", "Core"),
    ("audit", "core"),
    (".venv", "_audit"),
    ("front", "end/"),
    ("scr", "ipts/"),
    ("AUD", "IT_"),
    ("117", "4285749"),
    ("Lib", "rary"),
    ("Application", " Support"),
    ("launch", "d"),
))


def forbidden_terms(root: Path) -> tuple[str, ...]:
    extra = load_config(root).strings("boundary.extra_forbidden")
    return tuple(dict.fromkeys((*BUILTIN_TERMS, *extra)))


def kernel_directory() -> Path:
    return Path(__file__).resolve().parent


def boundary_violations(root: Path, *, kernel_dir: Path | None = None) -> list[str]:
    kernel = kernel_dir or kernel_directory()
    violations: list[str] = []
    terms = forbidden_terms(root)
    for path in sorted(kernel.glob("*.py")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            violations.append(f"{path}: 不可读：{exc}")
            continue
        for term in terms:
            if term and term in text:
                line = next((index for index, value in enumerate(text.splitlines(), 1) if term in value), 0)
                try:
                    display = path.relative_to(root)
                except ValueError:
                    display = path
                violations.append(f"{display}:{line}: 内核边界词 `{term}`")
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)
    violations = boundary_violations(args.root.resolve())
    if violations:
        print("devkit 内核边界违规：", file=sys.stderr)
        for violation in violations:
            print(f"  {violation}", file=sys.stderr)
        return 1
    print("devkit 内核边界检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

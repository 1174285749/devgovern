#!/usr/bin/env python3
"""Thin mise launcher for repository development tools (spec 178).

Only the Python standard library is used here; this module intentionally knows nothing about
the audit product.  It exists so Makefile targets, hooks and CI can share one mise lookup and
one concise missing-tool message instead of each emitting their own command-not-found noise.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

MISE_VERSION = "2026.11.12"
INSTALL_HINT = (
    "缺少 mise：请运行 `curl -fsSL https://mise.run | MISE_VERSION=v2026.11.12 sh` 安装后重试。"
)


def find_mise() -> Path | None:
    """Locate mise on PATH or at the official installer path (which is often not on PATH)."""
    on_path = shutil.which("mise")
    if on_path:
        return Path(on_path)
    local = Path.home() / ".local" / "bin" / "mise"
    return local if local.is_file() and os.access(local, os.X_OK) else None


def run_mise(args: list[str]) -> int:
    mise = find_mise()
    if mise is None:
        print(INSTALL_HINT)
        return 2
    return subprocess.run([str(mise), *args], check=False).returncode


def main() -> int:
    parser = argparse.ArgumentParser(description="AuditCore development toolchain launcher")
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("check", help="fail with one concise hint when mise is missing")
    subparsers.add_parser("install", help="install pinned CLI tools through mise")
    run_parser = subparsers.add_parser("run", help="run a pinned CLI tool through mise exec")
    run_parser.add_argument("tool")
    run_parser.add_argument("tool_args", nargs=argparse.REMAINDER)
    args = parser.parse_args()

    if args.command == "check":
        return 0 if find_mise() is not None else run_mise([])
    if args.command == "install":
        return run_mise(["install"])
    tool_args = list(args.tool_args)
    if tool_args[:1] == ["--"]:
        tool_args = tool_args[1:]
    return run_mise(["exec", "--", args.tool, *tool_args])


if __name__ == "__main__":
    raise SystemExit(main())

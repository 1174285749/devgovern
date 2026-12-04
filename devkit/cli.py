"""Technology-neutral development-governance kernel command line."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.boundary import boundary_violations
from devkit.config import ConfigError, load_config
from devkit.drills import discover_drills, drill_coverage_findings

VERSION = "0.1.0"

TEMPLATE = '''schema_version = 1

[project]
name = "example"
master_ref = "main"
parallel_limit_default = 1

[commands]
check = ""
redline = ""
full = ""
arch = ""
'''


def _run(command: str, root: Path) -> int:
    print(f"devkit：{command}", flush=True)
    return subprocess.run(command, cwd=root, shell=True, check=False).returncode


def _config(root: Path) -> object:
    try:
        return load_config(root, required=True)
    except ConfigError as exc:
        print(f"devkit：{exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def cmd_check(args: argparse.Namespace) -> int:
    cfg = _config(args.root)
    return _run(cfg.require_string("commands.check"), args.root)


def cmd_gate(args: argparse.Namespace) -> int:
    from devkit.gate import main as gate_main
    return gate_main(args.gate_args or ["verify", "HEAD"], root=args.root)


def cmd_health(args: argparse.Namespace) -> int:
    from devkit.health import main as health_main
    argv = ["--root", str(args.root)]
    if args.no_route:
        argv.append("--no-route")
    return health_main(argv)


def cmd_status(args: argparse.Namespace) -> int:
    cfg = _config(args.root)
    drills = discover_drills(args.root)
    uncovered = drill_coverage_findings(args.root)
    print(f"project: {cfg.string('project.name', 'unknown')}")
    print(f"master: {cfg.string('project.master_ref', 'unknown')}")
    print(f"commands: {', '.join(sorted(cfg.table('commands'))) or 'none'}")
    print(f"drills: {len(drills)}; uncovered gates: {len(uncovered)}")
    print(f"boundary violations: {len(boundary_violations(args.root))}")
    return 1 if uncovered or boundary_violations(args.root) else 0


def cmd_doctor(args: argparse.Namespace) -> int:
    problems: list[str] = []
    try:
        cfg = load_config(args.root, required=True)
        for name in ("check", "redline", "full"):
            if not cfg.string(f"commands.{name}"):
                problems.append(f"commands.{name} 未声明")
    except ConfigError as exc:
        problems.append(str(exc))
        cfg = None
    if not shutil.which("git"):
        problems.append("git 不在 PATH")
    violations = boundary_violations(args.root)
    problems.extend(violations)
    if cfg is not None:
        problems.extend(f.detail for f in drill_coverage_findings(args.root))
    if problems:
        print("devkit doctor：")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print("devkit doctor：配置、边界和演练登记正常")
    return 0


def _write_initial_files(root: Path, *, overwrite: bool) -> int:
    target = root / "devkit.toml"
    if target.exists() and not overwrite:
        print(f"devkit：{target} 已存在，拒绝覆盖", file=sys.stderr)
        return 1
    root.mkdir(parents=True, exist_ok=True)
    target.write_text(TEMPLATE, encoding="utf-8")
    (root / ".devkit" / "drills").mkdir(parents=True, exist_ok=True)
    gates = root / ".devkit" / "gates.toml"
    if overwrite or not gates.exists():
        gates.write_text("# 登记需要破坏性演练守护的门禁。\n", encoding="utf-8")
    print(f"devkit：已写入 {target}；请填写 [commands] 后运行 devkit doctor")
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    return _write_initial_files(args.root, overwrite=False)


def cmd_adopt(args: argparse.Namespace) -> int:
    return _write_initial_files(args.root, overwrite=False)


def cmd_upgrade(args: argparse.Namespace) -> int:
    print(f"devkit {VERSION}：仓内内核尚无远端升级源；独立仓库发布后此命令进行固定版本升级")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="devkit", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="command", required=True)
    for name, handler, help_text in (
        ("check", cmd_check, "run the project-declared daily check command"),
        ("gate", cmd_gate, "run the kernel push-gate orchestration"),
        ("health", cmd_health, "run health checks"),
        ("status", cmd_status, "show machine-readable governance status summary"),
        ("doctor", cmd_doctor, "diagnose configuration and kernel boundary"),
        ("init", cmd_init, "create a new devkit.toml skeleton"),
        ("adopt", cmd_adopt, "adopt devkit in an existing repository"),
        ("upgrade", cmd_upgrade, "upgrade a pinned kernel when distributed externally"),
    ):
        child = sub.add_parser(name, help=help_text)
        child.set_defaults(handler=handler)
        if name == "gate":
            child.add_argument("gate_args", nargs=argparse.REMAINDER)
        if name == "health":
            child.add_argument("--no-route", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    args.root = args.root.resolve()
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())

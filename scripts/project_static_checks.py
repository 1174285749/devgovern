#!/usr/bin/env python3
"""Project-side static checks for devgovern's own gate."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_checks(root: Path, sha: str) -> list[str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    py = str((root / ".venv" / "bin" / "python") if (root / ".venv" / "bin" / "python").exists() else Path(sys.executable))
    failed: list[str] = []

    def step(label: str, command: list[str]) -> None:
        print(f"project-static：{label}…", flush=True)
        if subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL, check=False).returncode != 0:
            failed.append(label)

    step("Python 编译", [py, "-m", "compileall", "-q", "devkit", "scripts", "tests"])
    step("内核边界", [py, "devkit/boundary.py", "--root", str(root)])
    step("受保护文件防放宽", [py, "devkit/check_protected.py"])
    step("架构边界", [py, "scripts/arch_check.py"])
    step("文档结构", [py, "scripts/check_docs.py"])
    step("写入登记", [py, "scripts/check_writes.py"])
    if (root / ".rulesync").is_dir():
        step("rulesync 契约入口漂移", [
            "npx", "-y", "rulesync@43.12.0", "generate", "--check",
            "--targets", "agentsmd,claudecode,codexcli,cursor,kilo,mimocode,devin,agentsskills",
            "--features", "rules,skills",
        ])
    step("密钥扫描", [py, "devkit/gitleaks_scan.py", "detect"])
    if (root / ".devkit" / "jscpd.json").is_file():
        step("jscpd 克隆棘轮", [
            py, "devkit/dev_toolchain.py", "run", "jscpd", "--",
            "devkit", "scripts", "tests", "--config", ".devkit/jscpd.json",
            "--baseline", ".devkit/jscpd-baseline.json", "--fail-on-new-clones",
        ])
    if (root / ".devkit" / "lychee.toml").is_file():
        step("lychee 内部链接", [
            py, "devkit/dev_toolchain.py", "run", "lychee", "--",
            "--config", ".devkit/lychee.toml", "--root-dir", str(root),
            "docs/**/*.md", "README.md", "AGENTS.md",
        ])
    if (root / ".devkit" / "markdownlint-cli2.jsonc").is_file():
        step("markdownlint 格式", [
            py, "devkit/dev_toolchain.py", "run", "markdownlint-cli2", "--",
            "--config", ".devkit/markdownlint-cli2.jsonc", "docs/**/*.md", "README.md", "AGENTS.md",
        ])
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--sha", default="HEAD")
    args = parser.parse_args(argv)
    failures = run_checks(args.root.resolve(), args.sha)
    if failures:
        print("项目静态检查失败：" + "、".join(failures), file=sys.stderr)
        return 1
    print("项目静态检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

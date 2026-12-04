#!/usr/bin/env python3
"""Lightweight document contract for devgovern itself."""
from __future__ import annotations
from check_common import check_result

import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_HEADER = ["ID", "标题", "来源", "登记日期", "优先级", "状态", "备注"]
VALID_PRIORITIES = {"高", "中", "低"}
VALID_STATUSES = {"待处置", "已转出", "已放弃"}


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def rule_doc_problems(root: Path) -> list[str]:
    problems: list[str] = []
    rules = sorted((root / "docs" / "rules").glob("R*.md"))
    prefixes = {path.name[:3] for path in rules}
    expected = {f"R{index:02d}" for index in range(1, 16)}
    missing = sorted(expected - prefixes)
    if missing:
        problems.append("缺少规范文档：" + ", ".join(missing))
    for path in rules:
        text = path.read_text(encoding="utf-8")
        for section in ("## 机器契约", "## 演练要求"):
            if section not in text:
                problems.append(f"{path.relative_to(root)} 缺少 {section}")
    return problems


def adr_problems(root: Path) -> list[str]:
    problems: list[str] = []
    for path in sorted((root / "docs" / "decisions").glob("ADR-*.md")):
        text = path.read_text(encoding="utf-8")
        match = re.search(r"^## 质询记录\s*$([\s\S]*?)(?=^## |\Z)", text, re.MULTILINE)
        if not match:
            problems.append(f"{path.relative_to(root)} 缺少非空『质询记录』")
            continue
        lines = [line.strip() for line in match.group(1).splitlines() if line.strip().startswith("-")]
        if not lines or any(len(line.lstrip("- ")) < 8 for line in lines):
            problems.append(f"{path.relative_to(root)} 的『质询记录』为空或过短")
    return problems


def backlog_problems(root: Path) -> list[str]:
    path = root / "docs" / "BACKLOG.md"
    if not path.is_file():
        return ["缺少 docs/BACKLOG.md"]
    problems: list[str] = []
    rows: list[list[str]] = []
    header_found = False
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = _split_row(stripped)
        if cells[:len(EXPECTED_HEADER)] == EXPECTED_HEADER:
            header_found = True
            continue
        if set("".join(cells)) <= {"-", ":", " "}:
            continue
        if cells and cells[0].startswith("BL-"):
            if len(cells) != len(EXPECTED_HEADER):
                problems.append(f"BACKLOG 第 {line_no} 行应为 {len(EXPECTED_HEADER)} 列")
                continue
            rows.append(cells)
    if not header_found:
        problems.append("BACKLOG 缺少标准表头")
    seen: set[str] = set()
    if sum(1 for row in rows if row[5] == "待处置") > 12:
        problems.append("BACKLOG 待处置条目超过 12 条；先裁决做/放弃或转出的优先级")
    for ident, _title, source, registered, priority, status, note in rows:
        if not re.fullmatch(r"BL-\d{2,}", ident):
            problems.append(f"{ident}: ID 格式应为 BL-nn")
        if ident in seen:
            problems.append(f"{ident}: ID 重复")
        seen.add(ident)
        try:
            date.fromisoformat(registered)
        except ValueError:
            problems.append(f"{ident}: 登记日期应为 YYYY-MM-DD")
        if priority not in VALID_PRIORITIES:
            problems.append(f"{ident}: 优先级应为 高/中/低")
        if status not in VALID_STATUSES:
            problems.append(f"{ident}: 状态应为 待处置/已转出/已放弃")
        if status in {"已转出", "已放弃"} and not note:
            problems.append(f"{ident}: 已转出/已放弃必须写备注")
        if not source:
            problems.append(f"{ident}: 来源不得为空")
    return problems


def violations(root: Path = ROOT) -> list[str]:
    return rule_doc_problems(root) + adr_problems(root) + backlog_problems(root)


def main() -> int:
    return check_result("文档检查", violations(ROOT), "文档检查通过：R01–R15、ADR 质询记录和 BACKLOG 结构齐全")


if __name__ == "__main__":
    sys.exit(main())

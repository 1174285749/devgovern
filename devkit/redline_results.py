#!/usr/bin/env python3
"""Fail when a redline-marked test was skipped or xfailed in a pytest-reportlog file (spec 175 FR-1).

A redline test that does not execute is a redline test that cannot catch anything.  Skips and
xfails both surface as ``outcome = "skipped"`` in reportlog TestReport lines, so one comparison
covers both.  Only the Python standard library is used here; this module intentionally knows
nothing about the audit product beyond the ``redline`` pytest marker name.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.reportlog import iter_reportlog

SKIPPED_OUTCOMES = {"skipped"}


def _keywords_include_redline(keywords) -> bool:
    if isinstance(keywords, dict):
        return "redline" in keywords
    if isinstance(keywords, (list, tuple, set)):
        return "redline" in keywords
    return False


def redline_skipped_nodeids(reportlog_path: Path) -> tuple[str, ...]:
    """Nodeids of redline-marked tests reported as skipped/xfailed, deduplicated in order."""
    skipped: list[str] = []
    seen: set[str] = set()
    for item, bad in iter_reportlog(reportlog_path):
        if bad or item is None:
            continue
        if item.get("$report_type") != "TestReport":
            continue
        nodeid = item.get("nodeid")
        if not isinstance(nodeid, str) or not nodeid:
            continue
        if str(item.get("outcome", "")).lower() not in SKIPPED_OUTCOMES:
            continue
        if not _keywords_include_redline(item.get("keywords")):
            continue
        if nodeid not in seen:
            seen.add(nodeid)
            skipped.append(nodeid)
    return tuple(skipped)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("reportlog", type=Path, help="pytest-reportlog JSONL 结果文件")
    args = parser.parse_args(argv)
    if not args.reportlog.is_file():
        print(f"红线结果检查失败：reportlog 不存在 {args.reportlog}（测试根本没有产出结果）", file=sys.stderr)
        return 2
    skipped = redline_skipped_nodeids(args.reportlog)
    if not skipped:
        print("红线结果检查通过：没有红线测试被 skip/xfail。")
        return 0
    print(f"红线结果检查失败：{len(skipped)} 个红线测试被 skip/xfail，等于没有执行：", file=sys.stderr)
    for nodeid in skipped[:20]:
        print(f"  - {nodeid}", file=sys.stderr)
    print("红线测试不得 skip/xfail；确实需要移除时用 Protected-Change-Approved 流程删掉它。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

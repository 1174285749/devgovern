"""Build the nightly report's test-result section from the console log and the reportlog.

Only the Python standard library is used here; this module intentionally knows
nothing about the audit product. When pytest is SIGKILLed at the hard budget it
never prints a console summary, so the failure list and the slowest tests fall
back to the pytest-reportlog JSONL, which is written incrementally and survives
the kill (spec 174 FR-1).
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.reportlog import ReportLogSummary, format_slowest, slowest_tests, summarize_reportlog

SUMMARY_RE = re.compile(r"\d+ (passed|failed)")
FAILED_PREFIX = "FAILED"


def scan_console(log_path: Path) -> tuple[str | None, list[str]]:
    """The last pytest summary line and the FAILED lines of a console log, streamed.

    Returns ``(None, [])`` when the log is unreadable: callers must stay honest
    instead of fabricating a summary.
    """
    summary: str | None = None
    failures: list[str] = []
    try:
        handle = log_path.open(encoding="utf-8", errors="replace")
    except OSError:
        return None, []
    with handle:
        for line in handle:
            stripped = line.rstrip("\n")
            if stripped.startswith(FAILED_PREFIX):
                failures.append(stripped.removeprefix(FAILED_PREFIX).strip())
            if SUMMARY_RE.search(stripped):
                summary = stripped.strip()
    return summary, failures


def load_reportlog(path: Path | None) -> ReportLogSummary | None:
    if path is None:
        return None
    try:
        return summarize_reportlog(path)
    except OSError:
        return None


def build_result_section(
    *,
    rc: int,
    console_log: Path | None,
    reportlog: Path | None,
    fail_limit: int = 30,
    slow_limit: int = 30,
) -> str:
    """Markdown lines for the issue report: summary, failures, slowest tests.

    Console output is the primary source on a completed run (its FAILED lines
    carry the failure reason). The reportlog takes over when the console has no
    summary — interrupted or crashed runs — or the hard budget killed pytest
    (exit code 3), because reportlog rows are written incrementally.
    """
    console_summary: str | None = None
    console_failures: list[str] = []
    if console_log is not None:
        console_summary, console_failures = scan_console(console_log)
    summary = load_reportlog(reportlog)

    budget_exceeded = rc == 3
    use_reportlog = summary is not None and (budget_exceeded or console_summary is None)

    if console_summary is not None:
        head = f"- 结果：{console_summary}"
    else:
        head = f"- 结果：pytest 未产出汇总（中断或环境问题），退出码 {rc}"
        if summary is not None and summary.reported_nodeids:
            head += f"；reportlog 已记录 {len(summary.reported_nodeids)} 个测试"

    lines = [head]

    if use_reportlog:
        assert summary is not None
        failures = list(summary.failed_nodeids)
        source_note = "，来源 reportlog"
    else:
        failures = console_failures
        source_note = ""
    if failures:
        shown = failures[:fail_limit]
        lines.append(f"- 失败清单（前 {len(shown)} 条，共 {len(failures)} 条{source_note}）：")
        lines.append("```")
        lines.extend(shown)
        lines.append("```")

    durations = summary.durations if summary is not None else {}
    slowest = slowest_tests(durations, slow_limit)
    if slowest:
        lines.append(f"- 最慢的 {len(slowest)} 个测试（reportlog 实测，setup+call+teardown 合计）：")
        lines.append("<details><summary>展开</summary>")
        lines.append("")
        lines.append("```")
        lines.extend(format_slowest(slowest))
        lines.append("```")
        lines.append("")
        lines.append("</details>")

    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rc", type=int, required=True, help="test-full exit code")
    parser.add_argument("--log", type=Path, required=True, help="console log of the pytest run")
    parser.add_argument("--reportlog", type=Path, required=True, help="pytest-reportlog JSONL")
    parser.add_argument("--fail-limit", type=int, default=30)
    parser.add_argument("--slow-limit", type=int, default=30)
    args = parser.parse_args(argv)

    section = build_result_section(
        rc=args.rc,
        console_log=args.log,
        reportlog=args.reportlog,
        fail_limit=args.fail_limit,
        slow_limit=args.slow_limit,
    )
    print(section)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

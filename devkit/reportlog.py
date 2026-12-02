"""Read pytest-reportlog JSONL files without depending on pytest or the audit product."""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator, Mapping

FAILED_OUTCOMES = {"failed", "error"}


@dataclass(frozen=True)
class ReportLogSummary:
    failed_nodeids: tuple[str, ...]
    redline_failed_nodeids: tuple[str, ...]
    files_seen: tuple[str, ...]
    failed_files: tuple[str, ...]
    failures_by_file: dict[str, tuple[str, ...]]
    malformed_lines: int = 0
    # Total seconds per nodeid across setup/call/teardown rows; duplicate rows of
    # the same phase merge by max so a re-reported phase is not double counted.
    durations: dict[str, float] = field(default_factory=dict)
    # Distinct nodeids with at least one TestReport row, in first-seen order.
    # Rows exist only for phases that completed, so this is exactly the set of
    # tests the runner got to before a possible kill.
    reported_nodeids: tuple[str, ...] = ()


def iter_reportlog(path: Path) -> Iterator[tuple[dict[str, Any] | None, bool]]:
    """Yield ``(object, malformed)`` for each line; unknown/malformed lines are caller-visible."""
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                yield None, True
                continue
            yield (value if isinstance(value, dict) else None), not isinstance(value, dict)


def _has_keyword(keywords: Any, name: str) -> bool:
    if isinstance(keywords, dict):
        return name in keywords
    if isinstance(keywords, (list, tuple, set)):
        return name in keywords
    return False


def _file_part(nodeid: str) -> str:
    return nodeid.split("::", 1)[0]


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def summarize_reportlog(path: Path) -> ReportLogSummary:
    """Summarize test outcomes in one pass, deduplicating repeated phase reports."""
    failed: list[str] = []
    redline_failed: list[str] = []
    files_seen: list[str] = []
    reported: list[str] = []
    failures_by_file: dict[str, list[str]] = {}
    phase_durations: dict[tuple[str, str], float] = {}
    malformed = 0
    failed_set: set[str] = set()
    redline_set: set[str] = set()
    seen_set: set[str] = set()
    reported_set: set[str] = set()

    for item, bad in iter_reportlog(path):
        if bad:
            malformed += 1
            continue
        assert item is not None
        if item.get("$report_type") != "TestReport":
            continue
        nodeid = item.get("nodeid")
        if not isinstance(nodeid, str) or not nodeid:
            continue
        file_name = _file_part(nodeid)
        if file_name not in seen_set:
            seen_set.add(file_name)
            files_seen.append(file_name)
        if nodeid not in reported_set:
            reported_set.add(nodeid)
            reported.append(nodeid)
        duration = item.get("duration")
        when = item.get("when")
        if _is_number(duration) and isinstance(when, str) and when:
            key = (nodeid, when)
            if duration > phase_durations.get(key, float("-inf")):
                phase_durations[key] = duration
        if str(item.get("outcome", "")).lower() not in FAILED_OUTCOMES:
            continue
        if nodeid not in failed_set:
            failed_set.add(nodeid)
            failed.append(nodeid)
            failures_by_file.setdefault(file_name, []).append(nodeid)
        if _has_keyword(item.get("keywords"), "redline") and nodeid not in redline_set:
            redline_set.add(nodeid)
            redline_failed.append(nodeid)

    durations: dict[str, float] = {}
    for (nodeid, _when), duration in phase_durations.items():
        durations[nodeid] = durations.get(nodeid, 0.0) + duration

    frozen_failures = {file: tuple(nodeids) for file, nodeids in failures_by_file.items()}
    return ReportLogSummary(
        failed_nodeids=tuple(failed),
        redline_failed_nodeids=tuple(redline_failed),
        files_seen=tuple(files_seen),
        failed_files=tuple(frozen_failures),
        failures_by_file=frozen_failures,
        malformed_lines=malformed,
        durations=durations,
        reported_nodeids=tuple(reported),
    )


def slowest_tests(durations: Mapping[str, float], limit: int = 30) -> tuple[tuple[str, float], ...]:
    """The ``limit`` slowest ``(nodeid, total_seconds)`` pairs, slowest first."""
    if limit <= 0:
        return ()
    ordered = sorted(durations.items(), key=lambda pair: (-pair[1], pair[0]))
    return tuple((nodeid, seconds) for nodeid, seconds in ordered[:limit])


def format_slowest(pairs: tuple[tuple[str, float], ...]) -> list[str]:
    """One ``'  123.4s nodeid'`` line per pair, ready for a markdown code fence."""
    return [f"{seconds:8.1f}s {nodeid}" for nodeid, seconds in pairs]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    failures_parser = commands.add_parser("failures", help="print failed nodeids, one per line")
    failures_parser.add_argument("path", type=Path)
    slowest_parser = commands.add_parser("slowest", help="print slowest tests with durations")
    slowest_parser.add_argument("path", type=Path)
    slowest_parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args(argv)

    try:
        summary = summarize_reportlog(args.path)
    except OSError as exc:
        print(f"reportlog 不可读：{exc}", file=sys.stderr)
        return 2

    if args.command == "failures":
        for nodeid in summary.failed_nodeids:
            print(nodeid)
    else:
        for line in format_slowest(slowest_tests(summary.durations, args.limit)):
            print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

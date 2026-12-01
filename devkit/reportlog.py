"""Read pytest-reportlog JSONL files without depending on pytest or the audit product."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

FAILED_OUTCOMES = {"failed", "error"}


@dataclass(frozen=True)
class ReportLogSummary:
    failed_nodeids: tuple[str, ...]
    redline_failed_nodeids: tuple[str, ...]
    files_seen: tuple[str, ...]
    failed_files: tuple[str, ...]
    failures_by_file: dict[str, tuple[str, ...]]
    malformed_lines: int = 0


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


def summarize_reportlog(path: Path) -> ReportLogSummary:
    """Summarize test outcomes in one pass, deduplicating repeated phase reports."""
    failed: list[str] = []
    redline_failed: list[str] = []
    files_seen: list[str] = []
    failures_by_file: dict[str, list[str]] = {}
    malformed = 0
    failed_set: set[str] = set()
    redline_set: set[str] = set()
    seen_set: set[str] = set()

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
        if str(item.get("outcome", "")).lower() not in FAILED_OUTCOMES:
            continue
        if nodeid not in failed_set:
            failed_set.add(nodeid)
            failed.append(nodeid)
            failures_by_file.setdefault(file_name, []).append(nodeid)
        if _has_keyword(item.get("keywords"), "redline") and nodeid not in redline_set:
            redline_set.add(nodeid)
            redline_failed.append(nodeid)

    frozen_failures = {file: tuple(nodeids) for file, nodeids in failures_by_file.items()}
    return ReportLogSummary(
        failed_nodeids=tuple(failed),
        redline_failed_nodeids=tuple(redline_failed),
        files_seen=tuple(files_seen),
        failed_files=tuple(frozen_failures),
        failures_by_file=frozen_failures,
        malformed_lines=malformed,
    )

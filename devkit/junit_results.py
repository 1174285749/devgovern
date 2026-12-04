"""Read JUnit XML test results into the kernel's technology-neutral summary shape."""
from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ResultSummary:
    failed_nodeids: tuple[str, ...]
    redline_failed_nodeids: tuple[str, ...]
    files_seen: tuple[str, ...]
    failed_files: tuple[str, ...]
    failures_by_file: dict[str, tuple[str, ...]]
    malformed_lines: int = 0
    durations: dict[str, float] = field(default_factory=dict)
    reported_nodeids: tuple[str, ...] = ()


def _testsuite_elements(root: ET.Element) -> list[ET.Element]:
    if root.tag == "testsuite":
        return [root]
    return [element for element in root.iter() if element.tag == "testsuite"]


def parse_junit(path: Path) -> ResultSummary:
    """Parse one JUnit XML file.

    ``file`` attributes are used when producers provide them; otherwise the
    testcase classname is the grouping key.  Redline markings are intentionally
    empty because JUnit XML has no universal marker vocabulary.
    """
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        raise ValueError(f"JUnit XML 不可读：{exc}") from exc
    failed: list[str] = []
    files_seen: list[str] = []
    reported: list[str] = []
    failures_by_file: dict[str, list[str]] = {}
    durations: dict[str, float] = {}
    seen_files: set[str] = set()
    failed_set: set[str] = set()
    reported_set: set[str] = set()
    for suite in _testsuite_elements(root):
        for case in suite.iter("testcase"):
            classname = str(case.get("classname") or "")
            name = str(case.get("name") or "unnamed")
            nodeid = f"{classname}::{name}" if classname else name
            file_name = str(case.get("file") or classname or "unknown")
            if file_name not in seen_files:
                seen_files.add(file_name)
                files_seen.append(file_name)
            if nodeid not in reported_set:
                reported_set.add(nodeid)
                reported.append(nodeid)
            try:
                durations[nodeid] = durations.get(nodeid, 0.0) + float(case.get("time") or 0)
            except (TypeError, ValueError):
                pass
            is_failure = any(child.tag in {"failure", "error"} for child in case)
            if is_failure and nodeid not in failed_set:
                failed_set.add(nodeid)
                failed.append(nodeid)
                failures_by_file.setdefault(file_name, []).append(nodeid)
    return ResultSummary(
        tuple(failed),
        (),
        tuple(files_seen),
        tuple(sorted(failures_by_file)),
        {key: tuple(values) for key, values in failures_by_file.items()},
        0,
        durations,
        tuple(reported),
    )

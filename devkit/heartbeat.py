"""Heartbeat persistence and command-budget reading for the spec-179 health check.

Only the Python standard library is used here; this module intentionally knows nothing about
the audit product.  The heartbeat format is append-only TSV:

    UTC ISO time <TAB> gate <TAB> commit <TAB> duration seconds <TAB> result
"""
from __future__ import annotations

import argparse
import os
import re
import statistics
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config
from devkit.timeparse import parse_iso_time
HEARTBEAT_NAME = "heartbeat.tsv"


@dataclass(frozen=True)
class HeartbeatRow:
    at: datetime
    gate: str
    commit: str
    duration_seconds: float
    result: str


@dataclass(frozen=True)
class DurationStats:
    count: int
    median_seconds: float
    p90_seconds: float


@dataclass(frozen=True)
class BudgetBreach:
    gate: str
    command: str
    median_seconds: float
    p90_seconds: float
    budget_seconds: int
    count: int


def default_state_dir(root: Path | None = None) -> Path:
    root = root or Path.cwd()
    cfg = load_config(root)
    env_name = cfg.string("project.state_env", "DEVKIT_STATE_DIR") or "DEVKIT_STATE_DIR"
    configured = os.environ.get(env_name) or os.environ.get("DEVKIT_STATE_DIR")
    if configured:
        return Path(configured).expanduser()
    configured_path = cfg.path_value("project.state_dir")
    if configured_path is not None:
        return configured_path
    return Path.home() / ".cache" / "devkit"


def heartbeat_path(state_dir: Path | None = None) -> Path:
    return (state_dir or default_state_dir()) / HEARTBEAT_NAME


def _clean_field(value: object) -> str:
    return str(value).replace("\t", " ").replace("\n", " ").strip()


def append_heartbeat(
    gate: str,
    commit: str,
    duration_seconds: float,
    result: str,
    *,
    path: Path | None = None,
    state_dir: Path | None = None,
    at: datetime | None = None,
) -> None:
    """Append one heartbeat row.  Observability must never break the gate itself."""
    at = at or datetime.now(timezone.utc)
    if at.tzinfo is None:
        at = at.replace(tzinfo=timezone.utc)
    target = path or heartbeat_path(state_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    duration = max(0.0, float(duration_seconds))
    row = "\t".join((
        at.isoformat(timespec="seconds"),
        _clean_field(gate),
        _clean_field(commit),
        f"{duration:.3f}".rstrip("0").rstrip("."),
        _clean_field(result),
    ))
    with target.open("a", encoding="utf-8") as handle:
        handle.write(row + "\n")


_parse_time = parse_iso_time


def read_heartbeats(path: Path) -> list[HeartbeatRow]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows: list[HeartbeatRow] = []
    for line in lines:
        parts = line.split("\t")
        if len(parts) != 5:
            continue
        at = _parse_time(parts[0])
        try:
            duration = float(parts[3])
        except ValueError:
            continue
        if at is None or not parts[1]:
            continue
        rows.append(HeartbeatRow(at, parts[1], parts[2], duration, parts[4]))
    return rows


def parse_agents_budgets(path: Path) -> dict[str, int]:
    """Read numeric minute budgets only from the contract's common-command table.

    Both the original Chinese heading and its English equivalent are accepted; projects
    may be Chinese- or English-first without changing the kernel.  Rows without a numeric
    minute budget deliberately produce no budget instead of inventing one here.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    in_section = False
    budgets: dict[str, int] = {}
    headings = {"## 常用命令", "## common commands"}
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("## "):
            in_section = stripped.lower() in headings
            continue
        if not in_section or not stripped.startswith("|") or "---" in stripped:
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) < 3 or cells[0] in {"命令", "Command", "command"}:
            continue
        match = re.search(r"≤\s*(\d+(?:\.\d+)?)\s*(?:分钟|minutes?|mins?)\b", cells[2], re.IGNORECASE)
        if not match:
            continue
        seconds = int(float(match.group(1)) * 60)
        for command in re.findall(r"`([^`]+)`", cells[0]):
            budgets[command] = seconds
    return budgets


def percentile(values: list[float], fraction: float) -> float:
    """Linear-interpolated percentile; deterministic for small operational samples."""
    if not values:
        raise ValueError("percentile requires at least one value")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def duration_stats(
    rows: list[HeartbeatRow],
    gate: str,
    *,
    now: datetime | None = None,
    window_days: int = 7,
) -> DurationStats:
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=window_days)
    # pass-cached rows prove the gate ran but did not redo validation; sub-second legacy
    # push-gate rows are cache/test-shaped rather than real fast validation and must not hide cost.
    values = [
        row.duration_seconds
        for row in rows
        if row.gate == gate and row.at >= cutoff and row.result != "pass-cached"
        and not (gate == "push-gate" and row.duration_seconds < 1.0)
    ]
    if not values:
        return DurationStats(0, 0.0, 0.0)
    return DurationStats(len(values), statistics.median(values), percentile(values, 0.9))


def budget_breaches(
    rows: list[HeartbeatRow],
    budgets: dict[str, int],
    gate_commands: dict[str, str],
    *,
    now: datetime | None = None,
) -> list[BudgetBreach]:
    """Gates whose seven-day median duration exceeds the AGENTS.md budget."""
    breaches: list[BudgetBreach] = []
    for gate, command in sorted(gate_commands.items()):
        budget = budgets.get(command)
        if budget is None:
            continue
        stats = duration_stats(rows, gate, now=now)
        if stats.count and stats.median_seconds > budget:
            breaches.append(BudgetBreach(
                gate=gate,
                command=command,
                median_seconds=stats.median_seconds,
                p90_seconds=stats.p90_seconds,
                budget_seconds=budget,
                count=stats.count,
            ))
    return breaches


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    append = sub.add_parser("append")
    append.add_argument("gate")
    append.add_argument("commit")
    append.add_argument("duration_seconds", type=float)
    append.add_argument("result")
    append.add_argument("--state-dir", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "append":
        try:
            append_heartbeat(
                args.gate,
                args.commit,
                args.duration_seconds,
                args.result,
                state_dir=args.state_dir,
            )
        except OSError as exc:
            print(f"heartbeat：写入失败但不拦截门禁：{exc}", file=sys.stderr)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())

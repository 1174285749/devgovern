"""Shared ISO timestamp parsing used by heartbeat and signal machinery."""
from __future__ import annotations

from datetime import datetime, timezone


def parse_iso_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed

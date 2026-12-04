"""Shared finding value object for the spec-179 health check."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class HealthFinding:
    """One deduplicated health finding.

    ``category`` groups the failure mode; ``key`` is stable machine identity used in the
    GitHub issue marker and green-streak state.  ``detail`` is short, human-readable evidence.
    """

    category: str
    key: str
    detail: str

    @property
    def title(self) -> str:
        return f"[health] {self.category}:{self.key}"

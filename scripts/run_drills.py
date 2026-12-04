#!/usr/bin/env python3
"""Run all registered destructive drills and fail unless every one is effective."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from devkit.drills import discover_drills, run_drill


def main() -> int:
    drills = discover_drills(ROOT)
    if not drills:
        print("没有已登记演练", file=sys.stderr)
        return 1
    failed = []
    for drill in drills:
        result = run_drill(ROOT, drill)
        print(f"{drill.name}: {result.status} ({result.returncode}) {result.output}")
        if result.status != "effective":
            failed.append(drill.name)
    if failed:
        print("演练失败/失效：" + ", ".join(failed), file=sys.stderr)
        return 1
    print(f"{len(drills)} 个演练全部有效")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

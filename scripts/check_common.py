"""Shared output shape for small project-side check commands."""
from __future__ import annotations


def check_result(label: str, problems: list[str], ok_message: str) -> int:
    if problems:
        print(f"{label}失败：")
        for problem in problems:
            print(f"- {problem}")
        return 1
    print(ok_message)
    return 0

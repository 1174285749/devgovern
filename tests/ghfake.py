"""Shared fake GitHub CLI label handling for route/health tests."""
import json


def handle_label(args, labels):
    if args[:2] == ["label", "list"]:
        return {"returncode": 0, "stdout": json.dumps([{"name": n} for n in sorted(labels)]), "stderr": ""}
    if args[:2] == ["label", "create"]:
        labels.add(args[2])
        return {"returncode": 0, "stdout": "", "stderr": ""}
    return None

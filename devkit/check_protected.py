#!/usr/bin/env python3
"""Fail when protected files are loosened or weakened relative to the merge base (spec 175 FR-1).

Protected files are declared in ``.devkit/protected.toml``.  Each entry is a set of globs plus a
direction:

- ``loosen = "added"``   — new items or increased gauges count as loosening (baselines, waivers)
- ``loosen = "removed"`` — removed lines/items count as weakening (redline test files)

The comparison runs between the merge base of HEAD and ``master`` (or ``--base``) and the current
working tree content, so uncommitted loosening is caught as early as committed loosening.  Pure
reordering and pure formatting do not count: lines are normalized and compared as multisets, and
JSON documents are flattened into order-independent items.  A violation is accepted only when some
commit on this branch carries the trailer ``Protected-Change-Approved: <原因>``.

Redline test files are protected in the ``removed`` direction automatically: any file under
redline tests declared by the project command at the merge base (or now) is
compared line-wise.  Removing the decorator is itself a removed line, so protection cannot be
switched off silently.

Files that did not exist at the merge base are new and cannot loosen anything; deleting a protected
file always counts as a violation.  Any ``*_baseline.json`` not covered by the manifest fails closed.

Only the Python standard library and the ``git`` executable are used here; this module intentionally
knows nothing about the audit product.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.config import load_config
from devkit.upstream import UpstreamError, merge_base_upstream

DEFAULT_MANIFEST = ".devkit/protected.toml"
APPROVAL_TRAILER = "Protected-Change-Approved:"
BASELINE_GLOB = "*_baseline.json"

DIRECTIONS = {"added", "removed"}
FORMATS = {"json", "lines"}


class ProtectedError(RuntimeError):
    pass


def _git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    proc = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, env=env)
    if check and proc.returncode != 0:
        raise ProtectedError(f"git {' '.join(args)} 失败：{proc.stderr.strip()[:200]}")
    return proc


def merge_base(root: Path, base_ref: str = "master") -> str:
    proc = _git(root, "merge-base", "HEAD", base_ref, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ProtectedError(
            f"无法确定 HEAD 与 {base_ref} 的 merge-base（浅克隆或缺少本地 master？）；"
            "可用 --base <sha> 显式指定比较基点"
        )
    return proc.stdout.strip()


def base_file_content(root: Path, base: str, path: str) -> str | None:
    proc = _git(root, "cat-file", "-e", f"{base}:{path}", check=False)
    if proc.returncode != 0:
        return None
    return _git(root, "show", f"{base}:{path}").stdout


def worktree_file_content(root: Path, path: str) -> str | None:
    target = root / path
    if not target.is_file():
        return None
    try:
        return target.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def tracked_and_untracked(root: Path) -> list[str]:
    files: set[str] = set()
    for args in (("ls-files",), ("ls-files", "--others", "--exclude-standard")):
        proc = _git(root, *args, check=False)
        if proc.returncode == 0:
            files.update(line for line in proc.stdout.splitlines() if line)
    return sorted(files)


def base_tree_files(root: Path, base: str) -> list[str]:
    proc = _git(root, "ls-tree", "-r", "--name-only", base, check=False)
    if proc.returncode != 0:
        return []
    return [line for line in proc.stdout.splitlines() if line]


# ---------------------------------------------------------------------------
# extraction

def normalize_line(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()


def extract_lines(text: str, line_pattern: str | None = None) -> Counter:
    """Normalized non-empty, non-comment lines as a multiset of ``("$line", line)`` items."""
    pattern = re.compile(line_pattern) if line_pattern else None
    items: Counter = Counter()
    for raw in text.splitlines():
        line = normalize_line(raw)
        if not line or line.startswith("#"):
            continue
        if pattern and not pattern.search(raw):
            continue
        items[("$line", line)] += 1
    return items


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def flatten_json(obj, *, fields: list[str] | None = None) -> dict:
    """Flatten a JSON document into ``{"set": Counter, "gauge": {path: number}}``.

    List elements are opaque order-independent set items; numeric leaves inside objects are
    gauges (only decrease counts as tightening); everything else is a set item.
    """
    sets: Counter = Counter()
    gauges: dict[str, float] = {}

    def walk(value, path: str, depth: int) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if depth == 0 and fields is not None and key not in fields:
                    continue
                walk(child, f"{path}.{key}", depth + 1)
        elif isinstance(value, list):
            for element in value:
                sets[(f"{path}[]", _canonical(element))] += 1
        elif isinstance(value, bool) or value is None or isinstance(value, str):
            sets[(path, _canonical(value))] += 1
        elif isinstance(value, (int, float)):
            gauges[path] = gauges.get(path, 0) + value
        else:  # pragma: no cover - json types are exhaustive
            sets[(path, _canonical(str(value)))] += 1

    if isinstance(obj, list):
        # top-level arrays (e.g. the gitleaks baseline) have no field filtering
        for element in obj:
            sets[("$[]", _canonical(element))] += 1
        return {"set": sets, "gauge": gauges}
    walk(obj, "$", 0)
    return {"set": sets, "gauge": gauges}


def extract_items(fmt: str, text: str, *, fields: list[str] | None, line_pattern: str | None) -> dict:
    if fmt == "lines":
        return {"set": extract_lines(text, line_pattern), "gauge": {}}
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtectedError(f"JSON 解析失败：{exc}") from exc
    return flatten_json(document, fields=fields)


# ---------------------------------------------------------------------------
# comparison

def compare_items(fmt: str, direction: str, base_items: dict, cur_items: dict) -> list[str]:
    """Human-readable violations of ``direction`` between merge-base and current items."""
    violations: list[str] = []
    base_sets: Counter = base_items["set"]
    cur_sets: Counter = cur_items["set"]
    base_gauges: dict[str, float] = base_items["gauge"]
    cur_gauges: dict[str, float] = cur_items["gauge"]

    def describe(path: str, value: str) -> str:
        preview = value if len(value) <= 120 else value[:117] + "..."
        return preview if path == "$line" else f"{path} = {preview}"

    if direction == "added":
        for key, count in sorted((cur_sets - base_sets).items()):
            path, value = key
            violations.append(f"新增条目 {describe(path, value)}" + (f"（×{count}）" if count > 1 else ""))
        for path, value in sorted(cur_gauges.items()):
            if path not in base_gauges:
                violations.append(f"新增计量项 {path} = {value}")
            elif value > base_gauges[path]:
                violations.append(f"计量项变大 {path}: {base_gauges[path]} -> {value}")
    else:  # removed
        for key, count in sorted((base_sets - cur_sets).items()):
            path, value = key
            violations.append(f"删除条目 {describe(path, value)}" + (f"（×{count}）" if count > 1 else ""))
        for path, value in sorted(base_gauges.items()):
            if path in cur_gauges and value > cur_gauges[path]:
                violations.append(f"计量项变小 {path}: {value} -> {cur_gauges[path]}")
    return violations


# ---------------------------------------------------------------------------
# manifest

def manifest_path(root: Path) -> Path:
    return load_config(root).path_value("protected.manifest", DEFAULT_MANIFEST) or (root / DEFAULT_MANIFEST)


def load_manifest(root: Path) -> list[dict]:
    path = manifest_path(root)
    if not path.is_file():
        raise ProtectedError(f"受保护清单 {path} 不存在")
    try:
        document = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProtectedError(f"{path} 解析失败：{exc}") from exc
    entries = document.get("protect")
    if not isinstance(entries, list) or not entries:
        raise ProtectedError(f"{path} 缺少 [[protect]] 条目")
    problems: list[str] = []
    normalized: list[dict] = []
    for index, entry in enumerate(entries):
        globs = entry.get("globs")
        loosen = entry.get("loosen")
        fmt = entry.get("format", "lines")
        if not isinstance(globs, list) or not globs or not all(isinstance(g, str) for g in globs):
            problems.append(f"条目 {index}: globs 必须是非空字符串数组")
            continue
        if loosen not in DIRECTIONS:
            problems.append(f"条目 {index}: loosen 必须是 added/removed，得到 {loosen!r}")
            continue
        if fmt not in FORMATS:
            problems.append(f"条目 {index}: format 必须是 json/lines，得到 {fmt!r}")
            continue
        fields = entry.get("fields")
        if fields is not None and not (isinstance(fields, list) and all(isinstance(f, str) for f in fields)):
            problems.append(f"条目 {index}: fields 必须是字符串数组")
            continue
        line_pattern = entry.get("line_pattern")
        if line_pattern is not None and not isinstance(line_pattern, str):
            problems.append(f"条目 {index}: line_pattern 必须是字符串")
            continue
        normalized.append({
            "globs": list(globs),
            "loosen": loosen,
            "format": fmt,
            "fields": fields,
            "line_pattern": line_pattern,
        })
    if problems:
        raise ProtectedError(f"{path} 结构非法：\n  " + "\n  ".join(problems))
    return normalized


def matches_any(path: str, globs: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in globs)


def manifest_covers(entries: list[dict], path: str) -> bool:
    return any(matches_any(path, entry["globs"]) for entry in entries)


# ---------------------------------------------------------------------------
# redline test discovery

def redline_test_files(root: Path, base: str | None) -> list[str]:
    """Project-declared redline test files.

    The kernel does not know how a language marks redline tests.  Projects declare
    ``protected.dynamic_files_command``; ``{base}`` is substituted with the merge
    base so deleted redline files remain protected too.
    """
    command = load_config(root).string("protected.dynamic_files_command")
    if not command:
        return []
    if base:
        command = command.replace("{base}", base)
    else:
        command = command.replace("{base}", "")
    proc = subprocess.run(
        command,
        cwd=root,
        shell=True,
        capture_output=True,
        text=True,
        env={key: value for key, value in os.environ.items() if not key.startswith("GIT_")},
        check=False,
    )
    if proc.returncode != 0:
        raise ProtectedError(f"动态受保护文件命令失败（{command}）：{(proc.stderr or proc.stdout).strip()[:200]}")
    return sorted(line.strip() for line in proc.stdout.splitlines() if line.strip())


# ---------------------------------------------------------------------------
# approval trailer

def approval_trailers(root: Path, base: str) -> list[str]:
    proc = _git(root, "log", "--format=%B", "--end-of-options", f"{base}..HEAD", check=False)
    if proc.returncode != 0:
        return []
    approvals: list[str] = []
    for line in proc.stdout.splitlines():
        stripped = line.strip()
        if stripped.startswith(APPROVAL_TRAILER):
            reason = stripped[len(APPROVAL_TRAILER):].strip()
            approvals.append(reason or "（未填原因）")
    return approvals


# ---------------------------------------------------------------------------
# main check

@dataclass(frozen=True)
class Evaluation:
    violations: list[str]
    base: str
    approvals: list[str]

    @property
    def effective_violations(self) -> list[str]:
        """Violations not covered by an approval trailer on this branch."""
        return [] if self.approvals else self.violations


def evaluate(root: Path, *, base: str | None = None, base_ref: str | None = None) -> Evaluation:
    violations, resolved_base = check_protected(root, base=base, base_ref=base_ref)
    approvals = approval_trailers(root, resolved_base) if violations else []
    return Evaluation(violations, resolved_base, approvals)


def check_protected(root: Path, *, base: str | None = None, base_ref: str | None = None) -> tuple[list[str], str]:
    """Return (violations, base sha).  Violations are strings with file context."""
    entries = load_manifest(root)
    cfg = load_config(root)
    if base is None:
        explicit = base_ref or cfg.string("protected.base_ref")
        try:
            base = merge_base_upstream(root, explicit=explicit)[0]
        except UpstreamError as exc:
            raise ProtectedError(f"{exc}；可用 --base <sha> 显式指定比较基点") from exc

    dynamic = [
        {"globs": sorted(redline_test_files(root, base)), "loosen": "removed",
         "format": "lines", "fields": None, "line_pattern": None, "dynamic": True},
    ]
    all_entries = [dict(entry, dynamic=False) for entry in entries] + dynamic

    base_files = set(base_tree_files(root, base))
    work_files = set(tracked_and_untracked(root))
    violations: list[str] = []

    for entry in all_entries:
        globs = entry["globs"]
        if not globs:
            continue
        paths = sorted({p for p in base_files | work_files if matches_any(p, globs)})
        for path in paths:
            base_text = base_file_content(root, base, path) if path in base_files else None
            cur_text = worktree_file_content(root, path) if (root / path).is_file() else None
            label = f"{path}（{entry['loosen']} 方向" + ("，红线测试" if entry["dynamic"] else "") + "）"
            if base_text is None:
                continue  # new file: nothing protected yet
            if cur_text is None:
                violations.append(f"{label}: 文件被删除")
                continue
            if base_text == cur_text:
                continue
            try:
                base_items = extract_items(entry["format"], base_text,
                                           fields=entry["fields"], line_pattern=entry["line_pattern"])
                cur_items = extract_items(entry["format"], cur_text,
                                          fields=entry["fields"], line_pattern=entry["line_pattern"])
            except ProtectedError as exc:
                violations.append(f"{label}: {exc}")
                continue
            for violation in compare_items(entry["format"], entry["loosen"], base_items, cur_items):
                violations.append(f"{label}: {violation}")

    for path in sorted(work_files):
        name = path.rsplit("/", 1)[-1]
        if fnmatch.fnmatchcase(name, BASELINE_GLOB) and not manifest_covers(entries, path):
            violations.append(f"{path}: *_baseline.json 未登记进 {manifest_path(root)}")

    return violations, base


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--base", default=None, help="比较基点 sha；缺省为 merge-base HEAD master")
    parser.add_argument("--base-ref", default=None, help="比较分支；缺省读取 devkit.toml，回退 master")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        result = evaluate(root, base=args.base, base_ref=args.base_ref)
    except ProtectedError as exc:
        print(f"受保护文件检查无法执行：{exc}", file=sys.stderr)
        return 2
    violations, base, approvals = result.violations, result.base, result.approvals
    if not violations:
        print(f"受保护文件检查通过（基点 {base[:10]}）。")
        return 0
    header = f"受保护文件检查：{len(violations)} 项放宽/削弱（基点 {base[:10]}）："
    if approvals:
        print(header)
        for violation in violations[:50]:
            print(f"  - {violation}")
        print(f"本分支有提交带 {APPROVAL_TRAILER.strip()} 批准标记（{'；'.join(approvals[:3])}），放行。")
        return 0
    print(header, file=sys.stderr)
    for violation in violations[:50]:
        print(f"  - {violation}", file=sys.stderr)
    if len(violations) > 50:
        print(f"  - … 另 {len(violations) - 50} 项", file=sys.stderr)
    print("放宽基线或削弱红线测试必须先经用户点头：让用户确认后，在提交信息里加一行\n"
          f"  {APPROVAL_TRAILER} <原因>\n"
          "收紧（删除条目、减小数值、新增红线断言）不需要批准。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())

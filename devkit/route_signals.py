"""Route nightly engineering signals to deduplicated GitHub issues.

Only the Python standard library plus the ``git``/``gh`` executables are used here;
this module intentionally knows nothing about the audit product.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from devkit.reportlog import ReportLogSummary, summarize_reportlog

FLAKY_WINDOW_DAYS = 14
FLAKY_MIN_DISTINCT_COMMITS = 3
SLOW_SUITE_SECONDS = 90 * 60
DEFAULT_REPO = "1174285749/AuditCore"
LABELS = {
    "nightly-failure": ("5319E7", "夜间全量测试中按文件追踪的失败"),
    "flaky": ("F9D0C4", "推送闸门首轮失败、串行重跑通过的负载敏感测试"),
    "slow-suite": ("FBCA04", "夜间全量测试耗时或硬预算信号"),
    "health": ("0E8A16", "spec 179 门禁体检发现"),
}

GhRunner = Callable[[list[str], str | None], dict[str, Any]]


@dataclass(frozen=True)
class Signal:
    kind: str
    key: str
    title: str
    label: str
    body: str

    @property
    def marker(self) -> str:
        digest = hashlib.sha256(f"{self.kind}\0{self.key}".encode("utf-8")).hexdigest()[:16]
        return f"<!-- auditcore-signal:{digest} -->"


@dataclass
class RouteResult:
    opened: list[str] = field(default_factory=list)
    reopened: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _parse_time(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def flaky_signals(
    path: Path,
    *,
    now: datetime | None = None,
    window_days: int = FLAKY_WINDOW_DAYS,
    min_commits: int = FLAKY_MIN_DISTINCT_COMMITS,
) -> tuple[str, ...]:
    """Nodeids seen in at least ``min_commits`` distinct commits inside the window."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=window_days)
    commits_by_node: dict[str, set[str]] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ()
    for line in lines:
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        stamp, sha, nodeid = parts[0], parts[1], parts[2]
        when = _parse_time(stamp)
        if when is None or when < cutoff or not sha or not nodeid:
            continue
        commits_by_node.setdefault(nodeid, set()).add(sha)
    return tuple(sorted(node for node, commits in commits_by_node.items() if len(commits) >= min_commits))


def slow_suite_needed(last_run: dict[str, Any], *, threshold_seconds: int = SLOW_SUITE_SECONDS) -> bool:
    """Whether the nightly full suite exceeded the duration budget or hit the hard budget."""
    if last_run.get("budget_exceeded") is True or last_run.get("exit_code") == 3:
        return True
    duration = last_run.get("duration_seconds")
    return isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration > threshold_seconds


def real_gh_runner(args: list[str], input_text: str | None = None) -> dict[str, Any]:
    exe = shutil.which("gh")
    if not exe:
        return {"returncode": 127, "stdout": "", "stderr": "gh 不可用"}
    try:
        proc = subprocess.run(
            [exe, *args],
            input=input_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"returncode": 127, "stdout": "", "stderr": str(exc)}
    return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr}


def _call_gh(runner: GhRunner, args: list[str], input_text: str | None = None) -> tuple[bool, str, str]:
    try:
        result = runner(args, input_text)
    except Exception as exc:  # a runner failure must not break nightly red/green reporting
        return False, "", str(exc)
    rc = result.get("returncode")
    stdout = str(result.get("stdout") or "")
    stderr = str(result.get("stderr") or "")
    return rc == 0, stdout, stderr or (f"退出码 {rc}" if rc else "")


def ensure_labels(repo: str, runner: GhRunner, result: RouteResult) -> None:
    ok, stdout, error = _call_gh(
        runner,
        ["label", "list", "--repo", repo, "--limit", "1000", "--json", "name"],
    )
    if not ok:
        result.errors.append(f"gh label list 失败：{error}")
        return
    try:
        existing = {item.get("name") for item in json.loads(stdout) if isinstance(item, dict)}
    except json.JSONDecodeError:
        existing = set()
        result.errors.append("gh label list 返回 JSON 无法解析")
    for label, (color, description) in LABELS.items():
        if label in existing:
            continue
        ok, _stdout, error = _call_gh(
            runner,
            ["label", "create", label, "--repo", repo, "--color", color, "--description", description],
        )
        if not ok and "already exists" not in error.lower():
            result.errors.append(f"gh label create {label} 失败：{error}")


def list_issues(repo: str, label: str, runner: GhRunner, result: RouteResult) -> list[dict[str, Any]]:
    ok, stdout, error = _call_gh(
        runner,
        [
            "issue", "list", "--repo", repo, "--label", label, "--state", "all", "--limit", "1000",
            "--json", "number,title,state,url,createdAt,body",
        ],
    )
    if not ok:
        result.errors.append(f"gh issue list --label {label} 失败：{error}")
        return []
    try:
        data = json.loads(stdout)
    except json.JSONDecodeError:
        result.errors.append(f"gh issue list --label {label} 返回 JSON 无法解析")
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def _fmt_started(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds")
    return str(value or "未知")


def _run_facts(last_run: dict[str, Any]) -> list[str]:
    return [
        f"- 夜间提交：`{last_run.get('commit', '未知')}`",
        f"- 开始时间：{_fmt_started(last_run.get('started_at'))}",
        f"- 耗时：{last_run.get('duration_seconds', '未知')} 秒；退出码：{last_run.get('exit_code', '未知')}",
    ]


def build_signals(summary: ReportLogSummary, flaky: tuple[str, ...], last_run: dict[str, Any]) -> list[Signal]:
    signals: list[Signal] = []
    for file_name in summary.failed_files:
        nodeids = summary.failures_by_file.get(file_name, ())
        body = "\n".join([
            "夜间全量测试中该文件出现失败。同一个文件只维护这个 issue；连续两晚变绿后自动关闭。",
            "",
            *_run_facts(last_run),
            "",
            "失败 nodeid：",
            "```",
            *nodeids,
            "```",
        ])
        signals.append(Signal("nightly-failure", file_name, f"[nightly] {file_name}", "nightly-failure", body))
    for nodeid in flaky:
        body = "\n".join([
            "同一 nodeid 在 14 天内出现在至少 3 个不同推送提交的 flaky.log 中。",
            "",
            *_run_facts(last_run),
            "",
            f"nodeid：`{nodeid}`",
        ])
        signals.append(Signal("flaky", nodeid, f"[flaky] {nodeid}", "flaky", body))
    if slow_suite_needed(last_run):
        body = "\n".join([
            "夜间全量耗时超过 90 分钟，或撞到了硬预算（退出码 3）。",
            "",
            *_run_facts(last_run),
        ])
        signals.append(Signal("slow-suite", "nightly-full", "[slow-suite]", "slow-suite", body))
    return [Signal(s.kind, s.key, s.title, s.label, s.body + "\n\n" + s.marker + "\n") for s in signals]


def _issue_number_from_url(url: str) -> int | None:
    tail = url.strip().rstrip("/").rsplit("/", 1)[-1]
    try:
        return int(tail)
    except ValueError:
        return None


def _candidate_issues(issues: list[dict[str, Any]], signal: Signal) -> list[dict[str, Any]]:
    matches = [
        issue for issue in issues
        if signal.marker in str(issue.get("body") or "") or issue.get("title") == signal.title
    ]
    return sorted(matches, key=lambda issue: (str(issue.get("state", "")).upper() != "OPEN", int(issue.get("number") or 0)))


def _close_issue(repo: str, runner: GhRunner, number: int, comment: str) -> tuple[bool, str]:
    ok, _stdout, error = _call_gh(
        runner,
        ["issue", "close", str(number), "--repo", repo, "--comment", comment],
    )
    return ok, error


def maintain_signal(repo: str, signal: Signal, issues: list[dict[str, Any]], runner: GhRunner, result: RouteResult) -> None:
    candidates = _candidate_issues(issues, signal)
    issue = candidates[0] if candidates else None
    for duplicate in candidates[1:]:
        if str(duplicate.get("state", "")).upper() == "OPEN" and isinstance(duplicate.get("number"), int):
            ok, error = _close_issue(repo, runner, duplicate["number"], "重复的信号 issue；保留最早的一个。")
            if ok:
                duplicate["state"] = "CLOSED"
                result.closed.append(signal.title)
            else:
                result.errors.append(f"关闭重复 issue #{duplicate['number']} 失败：{error}")

    if issue is None:
        ok, stdout, error = _call_gh(
            runner,
            ["issue", "create", "--repo", repo, "--title", signal.title, "--label", signal.label, "--body", signal.body],
        )
        if ok:
            result.opened.append(signal.title)
            number = _issue_number_from_url(stdout)
            issues.append({
                "number": number,
                "title": signal.title,
                "state": "OPEN",
                "url": stdout.strip(),
                "body": signal.body,
            })
        else:
            result.errors.append(f"创建 {signal.title} 失败：{error}")
        return

    number = issue.get("number")
    if str(issue.get("state", "")).upper() != "OPEN" and isinstance(number, int):
        ok, _stdout, error = _call_gh(runner, ["issue", "reopen", str(number), "--repo", repo])
        if ok:
            issue["state"] = "OPEN"
            result.reopened.append(signal.title)
        else:
            result.errors.append(f"重开 {signal.title} (#{number}) 失败：{error}")
    if issue.get("body") != signal.body and isinstance(number, int):
        ok, _stdout, error = _call_gh(runner, ["issue", "edit", str(number), "--repo", repo, "--body", signal.body])
        if ok:
            issue["body"] = signal.body
            result.updated.append(signal.title)
        else:
            result.errors.append(f"更新 {signal.title} (#{number}) 失败：{error}")


def load_json_object(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def load_signal_state(path: Path) -> dict[str, Any]:
    data = load_json_object(path)
    nightly = data.get("nightly_failure") if isinstance(data.get("nightly_failure"), dict) else {}
    return {"version": 1, "nightly_failure": nightly}


def write_signal_state(path: Path, state: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _empty_summary() -> ReportLogSummary:
    return ReportLogSummary((), (), (), (), {}, malformed_lines=0)


def _nightly_key_from_title(title: str) -> str | None:
    prefix = "[nightly] "
    return title[len(prefix):] if title.startswith(prefix) else None


def route_signals(
    *,
    state_dir: Path,
    reportlog: Path,
    flaky_log: Path,
    repo: str = DEFAULT_REPO,
    runner: GhRunner | None = None,
    now: datetime | None = None,
) -> RouteResult:
    """Maintain one GitHub issue per nightly failure/flaky/slow-suite signal.

    GitHub errors are collected in the result instead of raising: routing must never
    change the nightly suite's red/green verdict.
    """
    runner = runner or real_gh_runner
    result = RouteResult()
    last_run = load_json_object(state_dir / "last-run.json")
    try:
        summary = summarize_reportlog(reportlog)
    except OSError as exc:
        summary = _empty_summary()
        result.errors.append(f"reportlog 不可读：{exc}")

    ensure_labels(repo, runner, result)
    issues_by_label = {label: list_issues(repo, label, runner, result) for label in LABELS}
    flaky = flaky_signals(flaky_log, now=now)
    signals = build_signals(summary, flaky, last_run)
    active_nightly: set[str] = set()

    state_path = state_dir / "signal-state.json"
    state = load_signal_state(state_path)
    nightly_state: dict[str, Any] = state["nightly_failure"]

    for signal in signals:
        maintain_signal(repo, signal, issues_by_label[signal.label], runner, result)
        if signal.kind == "nightly-failure":
            active_nightly.add(signal.key)
            entry = nightly_state.setdefault(signal.key, {})
            entry["green_streak"] = 0
            entry["last_failed_at"] = (now or datetime.now(timezone.utc)).isoformat()

    for issue in list(issues_by_label["nightly-failure"]):
        key = _nightly_key_from_title(str(issue.get("title") or ""))
        if key is None or key in active_nightly:
            continue
        entry = nightly_state.setdefault(key, {})
        file_has_evidence = key in summary.files_seen
        completed_run = last_run.get("exit_code") == 0
        if file_has_evidence or completed_run:
            entry["green_streak"] = int(entry.get("green_streak") or 0) + 1
        else:
            entry["green_streak"] = 0
        if (
            int(entry.get("green_streak") or 0) >= 2
            and str(issue.get("state", "")).upper() == "OPEN"
            and isinstance(issue.get("number"), int)
        ):
            ok, error = _close_issue(
                repo,
                runner,
                issue["number"],
                "对应文件已连续两晚夜间全量变绿，自动关闭。",
            )
            if ok:
                issue["state"] = "CLOSED"
                result.closed.append(str(issue.get("title") or key))
            else:
                result.errors.append(f"关闭 {issue.get('title')} (#{issue['number']}) 失败：{error}")

    try:
        write_signal_state(state_path, state)
    except OSError as exc:
        result.errors.append(f"信号状态写入失败：{exc}")
    return result


def default_state_dir() -> Path:
    return Path(os.environ.get(
        "AUDIT_NIGHTLY_STATE_DIR",
        Path.home() / "Library" / "Application Support" / "auditcore-nightly",
    ))


def default_flaky_log(root: Path) -> Path:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        )
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = root / common
        return common / "auditcore-push-gate" / "flaky.log"
    except (OSError, subprocess.CalledProcessError):
        return root / ".git" / "auditcore-push-gate" / "flaky.log"


def reportlog_for_last_run(state_dir: Path, last_run: dict[str, Any]) -> Path | None:
    configured = last_run.get("reportlog")
    if configured:
        path = Path(str(configured))
        return path if path.is_absolute() else state_dir / path
    candidates = sorted(state_dir.glob("reportlog-*.jsonl"), key=lambda path: path.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    parser.add_argument("--repo", default=os.environ.get("AUDIT_NIGHTLY_REPO", DEFAULT_REPO))
    parser.add_argument("--flaky-log", type=Path)
    parser.add_argument("--reportlog", type=Path)
    args = parser.parse_args(argv)

    state_dir = args.state_dir
    last_run = load_json_object(state_dir / "last-run.json")
    reportlog = args.reportlog or reportlog_for_last_run(state_dir, last_run)
    if reportlog is None:
        print("route-signals：没有可读取的 reportlog，跳过。", file=sys.stderr)
        return 0
    flaky_log = args.flaky_log or default_flaky_log(Path.cwd())
    result = route_signals(state_dir=state_dir, reportlog=reportlog, flaky_log=flaky_log, repo=args.repo)
    print(
        "route-signals："
        f"开 {len(result.opened)}，重开 {len(result.reopened)}，更新 {len(result.updated)}，"
        f"关闭 {len(result.closed)}，错误 {len(result.errors)}"
    )
    for error in result.errors:
        print(f"route-signals：{error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

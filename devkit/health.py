"""Spec-179 health check orchestration: heartbeat, budget, drills, expiry and drift.

``make health`` reports; it does not clean, delete, repair or push.  Findings are routed to
deduplicated GitHub issues through the spec-173 route_signals primitives.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from typing import Any, Callable

from devkit.config import load_config
from devkit.drills import discover_drills, drill_coverage_findings, drill_result_findings, run_drill
from devkit.drift import scan_drift
from devkit.expiry import (
    compat_expiry_findings,
    known_failure_expiry_findings,
    protected_approval_expiry_findings,
    redline_override_expiry_findings,
)
from devkit.findings import HealthFinding
from devkit.heartbeat import (
    budget_breaches,
    default_state_dir,
    heartbeat_path,
    parse_agents_budgets,
    read_heartbeats,
)
from devkit.route_signals import (
    RouteResult,
    Signal,
    list_issues,
    load_json_object,
    maintain_signal,
    real_gh_runner,
    write_signal_state,
)

GhRunner = Callable[[list[str], str | None], dict[str, Any]]


@dataclass
class HealthReport:
    findings: list[HealthFinding]
    summary: str
    duration_seconds: float
    route_result: RouteResult | None = None
    drill_count: int = 0
    errors: list[str] = field(default_factory=list)


def heartbeat_staleness_findings(
    path: Path,
    *,
    now: datetime | None = None,
    expected_hours: dict[str, int] | None = None,
) -> list[HealthFinding]:
    now = now or datetime.now(timezone.utc)
    rows = read_heartbeats(path)
    findings: list[HealthFinding] = []
    for gate, hours in sorted((expected_hours or {}).items()):
        gate_rows = [row for row in rows if row.gate == gate]
        latest = max((row.at for row in gate_rows), default=None)
        missing = latest is None or now - latest > timedelta(hours=hours)
        if missing:
            when = latest.isoformat(timespec="seconds") if latest else "从未记录"
            findings.append(HealthFinding(
                "heartbeat-missing",
                gate,
                f"门禁 {gate} 超过 {hours} 小时没有心跳（最近：{when}）",
            ))
    return findings


def _gh_call(runner: GhRunner, args: list[str]) -> tuple[bool, Any, str]:
    try:
        result = runner(args, None)
    except Exception as exc:
        return False, None, str(exc)
    if result.get("returncode") != 0:
        return False, None, str(result.get("stderr") or result.get("stdout") or result.get("returncode"))
    try:
        return True, json.loads(str(result.get("stdout") or "null")), ""
    except json.JSONDecodeError as exc:
        return False, None, f"JSON 解析失败：{exc}"


def ci_coverage_findings(
    repo: str,
    *,
    branch: str,
    workflow: str,
    runner: GhRunner | None = None,
) -> list[HealthFinding]:
    """Whether the configured branch tip has a corresponding CI workflow run."""
    runner = runner or real_gh_runner
    ok, payload, error = _gh_call(runner, ["api", f"repos/{repo}/commits/{branch}"])
    if not ok or not isinstance(payload, dict) or not payload.get("sha"):
        return [HealthFinding("heartbeat-ci-unknown", workflow, f"无法读取远端 {branch} 或 {workflow} 运行：{error}")]
    branch_sha = str(payload["sha"])
    ok, runs, error = _gh_call(runner, [
        "run", "list", "--repo", repo, "--branch", branch, "--workflow", workflow,
        "--limit", "50", "--json", "headSha,url,createdAt,status,conclusion",
    ])
    if not ok or not isinstance(runs, list):
        return [HealthFinding("heartbeat-ci-unknown", workflow, f"无法读取 {workflow} 运行列表：{error}")]
    if any(isinstance(run, dict) and run.get("headSha") == branch_sha for run in runs):
        return []
    return [HealthFinding(
        "heartbeat-ci-missing",
        workflow,
        f"远端 {branch} {branch_sha[:12]} 没有对应的 {workflow} 运行（检查最近 50 次）",
    )]


def _int_table(cfg: object, dotted: str) -> dict[str, int]:
    table = cfg.table(dotted) if hasattr(cfg, "table") else {}
    return {
        str(key): value
        for key, value in table.items()
        if isinstance(value, int) and not isinstance(value, bool) and value > 0
    }


def format_summary(findings: list[HealthFinding], *, duration_seconds: float, artifact_path: Path) -> str:
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.category] = counts.get(finding.category, 0) + 1
    lines = [f"门禁体检：{len(findings)} 项发现（耗时 {duration_seconds:.1f}s）"]
    if counts:
        lines.append("分类：" + "；".join(f"{name}={count}" for name, count in sorted(counts.items())))
        lines.append("首要条目：")
        for finding in findings[:10]:
            lines.append(f"- {finding.category}:{finding.key} — {finding.detail[:110]}")
        if len(findings) > 10:
            lines.append(f"- …其余 {len(findings) - 10} 条见 issue 和机器可读结果")
    else:
        lines.append("心跳、预算、演练、到期和漂移检查均未发现异常。")
    lines.append(f"机器可读结果：{artifact_path}")
    return "\n".join(lines[:30])


def _write_health_artifacts(state_dir: Path, findings: list[HealthFinding], summary: str, duration: float) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": "devkit.health/v1",
        "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_seconds": duration,
        "finding_count": len(findings),
        "findings": [finding.__dict__ for finding in findings],
    }
    target = state_dir / "last-health.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    (state_dir / "health-summary.md").write_text(summary + "\n", encoding="utf-8")
    return target


def route_health_findings(
    findings: list[HealthFinding],
    *,
    state_dir: Path,
    repo: str | None = None,
    runner: GhRunner | None = None,
    now: datetime | None = None,
    marker_prefix: str = "devkit-signal",
) -> RouteResult:
    """Open/update one health issue per finding; close after two clean health runs."""
    runner = runner or real_gh_runner
    now = now or datetime.now(timezone.utc)
    repo = repo or "unknown/unknown"
    result = RouteResult()
    # Reuse the spec-173 primitives directly; labels are ensured by the normal nightly route too.
    from devkit.route_signals import ensure_labels
    ensure_labels(repo, runner, result)
    issues = list_issues(repo, "health", runner, result)
    state_path = state_dir / "signal-state.json"
    state = load_json_object(state_path)
    if not isinstance(state.get("nightly_failure"), dict):
        state["nightly_failure"] = {}
    health_state = state.setdefault("health", {})
    if not isinstance(health_state, dict):
        health_state = state["health"] = {}
    state.setdefault("version", 1)

    active_titles: set[str] = set()
    for finding in findings:
        body = "\n".join([
            "门禁体检发现该问题。同一发现只维护这个 issue；连续两次体检正常后自动关闭。",
            "",
            f"- 类别：`{finding.category}`",
            f"- 键：`{finding.key}`",
            f"- 证据：{finding.detail}",
            "",
            "体检只报告，不自动清理、不自动修复。",
        ])
        signal = Signal("health", finding.title, finding.title, "health", body, marker_prefix)
        signal = Signal(signal.kind, signal.key, signal.title, signal.label, signal.body + "\n\n" + signal.marker + "\n", marker_prefix)
        maintain_signal(repo, signal, issues, runner, result)
        active_titles.add(signal.title)
        entry = health_state.setdefault(signal.title, {})
        entry["green_streak"] = 0
        entry["last_seen_at"] = now.isoformat(timespec="seconds")

    for issue in issues:
        title = str(issue.get("title") or "")
        if not title.startswith("[health] ") or title in active_titles:
            continue
        entry = health_state.setdefault(title, {})
        entry["green_streak"] = int(entry.get("green_streak") or 0) + 1
        if int(entry.get("green_streak") or 0) >= 2 and str(issue.get("state", "")).upper() == "OPEN" and isinstance(issue.get("number"), int):
            from devkit.route_signals import _close_issue
            ok, error = _close_issue(repo, runner, issue["number"], "连续两次门禁体检未发现该问题，自动关闭。")
            if ok:
                issue["state"] = "CLOSED"
                result.closed.append(title)
            else:
                result.errors.append(f"关闭 {title} 失败：{error}")
    try:
        write_signal_state(state_path, state)
    except OSError as exc:
        result.errors.append(f"健康信号状态写入失败：{exc}")
    return result


def run_health(
    root: Path,
    *,
    state_dir: Path | None = None,
    now: datetime | None = None,
    route: bool = True,
    drills: bool = True,
    ci: bool = True,
    drift: bool = True,
    repo: str | None = None,
    runner: GhRunner | None = None,
) -> HealthReport:
    started = time.monotonic()
    now = now or datetime.now(timezone.utc)
    cfg = load_config(root)
    repo = repo or os.environ.get(cfg.string("project.repo_env", "DEVKIT_REPO") or "DEVKIT_REPO") or cfg.string("project.github_repo") or "unknown/unknown"
    state_dir = state_dir or default_state_dir(root)
    findings: list[HealthFinding] = []
    errors: list[str] = []

    heartbeats = read_heartbeats(heartbeat_path(state_dir))
    findings.extend(heartbeat_staleness_findings(
        heartbeat_path(state_dir),
        now=now,
        expected_hours=_int_table(cfg, "health.heartbeat_expected_hours"),
    ))
    findings.extend(
        HealthFinding(
            "budget-exceeded",
            breach.gate,
            f"{breach.gate} 最近 7 天 {breach.count} 次中位数 {breach.median_seconds:.0f}s，"
            f"P90 {breach.p90_seconds:.0f}s，超过 {breach.command} 预算 {breach.budget_seconds}s",
        )
        for breach in budget_breaches(
            heartbeats,
            parse_agents_budgets(root / "AGENTS.md"),
            {str(key): str(value) for key, value in cfg.table("health.budget_commands").items()},
            now=now,
        )
    )

    findings.extend(drill_coverage_findings(root))
    drill_count = 0
    if drills:
        for drill in discover_drills(root):
            drill_count += 1
            try:
                result = run_drill(root, drill)
            except Exception as exc:
                findings.append(HealthFinding("drill-ineffective", drill.name, f"演练 {drill.name} 执行异常：{exc}"))
            else:
                findings.extend(drill_result_findings([result]))

    findings.extend(known_failure_expiry_findings(cfg.path_value("expiry.known_failures", "known_failures.txt") or root / "known_failures.txt", now=now))
    findings.extend(compat_expiry_findings(root, now=now))
    findings.extend(redline_override_expiry_findings(state_dir, now=now))
    findings.extend(protected_approval_expiry_findings(root, now=now))

    if drift:
        try:
            findings.extend(scan_drift(root, now=now, state_dir=state_dir))
        except Exception as exc:
            findings.append(HealthFinding("drift-scan-error", "git", f"漂移扫描失败：{exc}"))
    if ci:
        workflow = cfg.string("health.ci_workflow")
        branch = cfg.string("health.ci_branch") or cfg.string("project.master_ref", "master") or "master"
        if workflow:
            findings.extend(ci_coverage_findings(repo, branch=branch, workflow=workflow, runner=runner))

    duration = time.monotonic() - started
    artifact = state_dir / "last-health.json"
    summary = format_summary(findings, duration_seconds=duration, artifact_path=artifact)
    _write_health_artifacts(state_dir, findings, summary, duration)
    route_result = None
    if route:
        route_result = route_health_findings(
            findings,
            state_dir=state_dir,
            repo=repo,
            runner=runner,
            now=now,
            marker_prefix=cfg.string("results.signal_marker", "devkit-signal") or "devkit-signal",
        )
    return HealthReport(findings, summary, duration, route_result, drill_count, errors)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--state-dir", type=Path)
    parser.add_argument("--repo", default=None)
    parser.add_argument("--no-route", action="store_true")
    parser.add_argument("--no-drills", action="store_true")
    parser.add_argument("--no-ci", action="store_true")
    parser.add_argument("--no-drift", action="store_true")
    args = parser.parse_args(argv)
    report = run_health(
        args.root,
        state_dir=args.state_dir,
        route=not args.no_route,
        drills=not args.no_drills,
        ci=not args.no_ci,
        drift=not args.no_drift,
        repo=args.repo,
    )
    print(report.summary)
    if report.route_result:
        print(
            f"健康信号路由：开 {len(report.route_result.opened)}，更新 {len(report.route_result.updated)}，"
            f"关闭 {len(report.route_result.closed)}，错误 {len(report.route_result.errors)}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

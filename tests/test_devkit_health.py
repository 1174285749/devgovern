"""Spec-179 health orchestration, summary and issue routing."""

import json

from tests.ghfake import handle_label
from datetime import datetime, timedelta, timezone
from pathlib import Path

from devkit.health import (
    ci_coverage_findings,
    format_summary,
    heartbeat_staleness_findings,
    route_health_findings,
    run_health,
)
from devkit.heartbeat import append_heartbeat
from devkit.findings import HealthFinding

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def test_nightly_missing_over_36h_is_reported(tmp_path):
    heartbeat = tmp_path / "heartbeat.tsv"
    append_heartbeat("nightly-full", "sha", 100, "pass", path=heartbeat, at=NOW - timedelta(hours=37))
    append_heartbeat("worktree-gc", "sha", 2, "pass", path=heartbeat, at=NOW - timedelta(hours=1))
    append_heartbeat("weekly-report", "sha", 2, "pass", path=heartbeat, at=NOW - timedelta(hours=1))

    findings = heartbeat_staleness_findings(
        heartbeat,
        now=NOW,
        expected_hours={"nightly-full": 36, "worktree-gc": 36, "weekly-report": 192},
    )

    assert len(findings) == 1
    assert findings[0].category == "heartbeat-missing"
    assert "nightly-full" in findings[0].detail


def test_nightly_within_36h_is_not_reported(tmp_path):
    heartbeat = tmp_path / "heartbeat.tsv"
    for gate in ("nightly-full", "worktree-gc", "weekly-report"):
        append_heartbeat(gate, "sha", 100, "pass", path=heartbeat, at=NOW - timedelta(hours=35))
    assert heartbeat_staleness_findings(
        heartbeat,
        now=NOW,
        expected_hours={"nightly-full": 36, "worktree-gc": 36, "weekly-report": 192},
    ) == []


def test_ci_coverage_reports_master_commit_without_matching_fast_ci_run():
    calls = []

    def fake_gh(args, input_text=None):
        calls.append(args)
        if args[:2] == ["api", "repos/example/repo/commits/master"]:
            return {"returncode": 0, "stdout": json.dumps({"sha": "m" * 40}), "stderr": ""}
        if args[:2] == ["run", "list"]:
            return {"returncode": 0, "stdout": json.dumps([{"headSha": "o" * 40, "url": "u"}]), "stderr": ""}
        return {"returncode": 1, "stdout": "", "stderr": "unexpected"}

    findings = ci_coverage_findings("example/repo", branch="master", workflow="fast-ci", runner=fake_gh)

    assert len(findings) == 1
    assert findings[0].category == "heartbeat-ci-missing"
    assert "fast-ci" in findings[0].detail


def test_ci_coverage_accepts_matching_run():
    def fake_gh(args, input_text=None):
        if args[:2] == ["api", "repos/example/repo/commits/master"]:
            return {"returncode": 0, "stdout": json.dumps({"sha": "m" * 40}), "stderr": ""}
        if args[:2] == ["run", "list"]:
            return {"returncode": 0, "stdout": json.dumps([{"headSha": "m" * 40, "url": "u"}]), "stderr": ""}
        return {"returncode": 1, "stdout": "", "stderr": "unexpected"}

    assert ci_coverage_findings("example/repo", branch="master", workflow="fast-ci", runner=fake_gh) == []


def test_summary_stays_one_screen_and_groups_counts(tmp_path):
    findings = [
        HealthFinding("heartbeat-missing", "nightly-full", "夜间超过 36 小时未运行"),
        HealthFinding("drill-ineffective", "g1", "演练通过但不应通过"),
    ]
    summary = format_summary(findings, duration_seconds=3.2, artifact_path=tmp_path / "last-health.json")

    assert len(summary.splitlines()) <= 30
    assert "2 项发现" in summary
    assert "heartbeat-missing" in summary
    assert "drill-ineffective" in summary


def edit_issue_body(issues, number, body):
    for issue in issues.values():
        if issue["number"] == number:
            issue["body"] = body
            return True
    return False


class FakeGh:
    def __init__(self):
        self.labels = {"nightly-failure", "flaky", "slow-suite", "health"}
        self.issues = {}
        self.next_number = 1
        self.create_calls = 0

    def __call__(self, args, input_text=None):
        label_result = handle_label(args, self.labels)
        if label_result is not None:
            return label_result
        if args[:2] == ["issue", "list"]:
            rows = list(self.issues.values()) if "--label" in args and args[args.index("--label") + 1] == "health" else []
            return {"returncode": 0, "stdout": json.dumps(rows), "stderr": ""}
        if args[:2] == ["issue", "create"]:
            title = args[args.index("--title") + 1]
            body = args[args.index("--body") + 1]
            number = self.next_number
            self.next_number += 1
            self.create_calls += 1
            self.issues[title] = {"number": number, "title": title, "state": "OPEN", "url": f"u{number}", "createdAt": "x", "body": body}
            return {"returncode": 0, "stdout": f"u{number}\n", "stderr": ""}
        if args[:2] == ["issue", "edit"]:
            number = int(args[2])
            body = args[args.index("--body") + 1]
            if edit_issue_body(self.issues, number, body):
                return {"returncode": 0, "stdout": "", "stderr": ""}
        if args[:2] == ["issue", "close"]:
            number = int(args[2])
            for issue in self.issues.values():
                if issue["number"] == number:
                    issue["state"] = "CLOSED"
                    return {"returncode": 0, "stdout": "", "stderr": ""}
        if args[:2] == ["issue", "reopen"]:
            number = int(args[2])
            for issue in self.issues.values():
                if issue["number"] == number:
                    issue["state"] = "OPEN"
                    return {"returncode": 0, "stdout": "", "stderr": ""}
        return {"returncode": 1, "stdout": "", "stderr": "unexpected gh args"}


def test_same_health_finding_twice_opens_one_issue_and_two_clean_runs_close_it(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    gh = FakeGh()
    finding = HealthFinding("heartbeat-missing", "nightly-full", "夜间超过 36 小时未运行")

    route_health_findings([finding], state_dir=state, repo="example/repo", runner=gh, now=NOW)
    route_health_findings([finding], state_dir=state, repo="example/repo", runner=gh, now=NOW)
    assert gh.create_calls == 1

    route_health_findings([], state_dir=state, repo="example/repo", runner=gh, now=NOW)
    issue = next(iter(gh.issues.values()))
    assert issue["state"] == "OPEN"
    route_health_findings([], state_dir=state, repo="example/repo", runner=gh, now=NOW)
    assert issue["state"] == "CLOSED"


def test_run_health_writes_machine_readable_artifact_and_summary(tmp_path):
    state = tmp_path / "state"
    heartbeat = state / "heartbeat.tsv"
    append_heartbeat("nightly-full", "sha", 1, "pass", path=heartbeat, at=NOW - timedelta(days=4))
    root = tmp_path / "repo"
    root.mkdir()
    (root / "AGENTS.md").write_text("## 常用命令\n\n| 命令 | 用途 | 预算 |\n|---|---|---|\n", encoding="utf-8")
    (root / "devkit.toml").write_text('[health]\nheartbeat_expected_hours = { nightly-full = 36 }\n', encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "known_failures.txt").write_text("# empty\n", encoding="utf-8")

    report = run_health(
        root,
        state_dir=state,
        now=NOW,
        route=False,
        drills=False,
        ci=False,
        drift=False,
    )

    assert (state / "last-health.json").is_file()
    assert (state / "health-summary.md").is_file()
    assert any(f.category == "heartbeat-missing" for f in report.findings)
    assert "health-summary" in report.summary or "门禁体检" in report.summary

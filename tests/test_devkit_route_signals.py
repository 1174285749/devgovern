"""Signal routing from machine-readable nightly output to deduplicated GitHub issues."""

from datetime import datetime, timedelta, timezone

from devkit.route_signals import flaky_signals, slow_suite_needed


def test_flaky_threshold_boundary_two_commits_does_not_open_three_does(tmp_path):
    log = tmp_path / "flaky.log"
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    node = "tests/test_x.py::test_flaky"
    rows = []
    for index, sha in enumerate(("a" * 40, "b" * 40)):
        rows.append(f"{(now - timedelta(days=index)).isoformat()}\t{sha}\t{node}\n")
    log.write_text("".join(rows), encoding="utf-8")
    assert flaky_signals(log, now=now) == ()

    rows.append(f"{now.isoformat()}\t{'c' * 40}\t{node}\n")
    log.write_text("".join(rows), encoding="utf-8")
    assert flaky_signals(log, now=now) == (node,)


def test_flaky_entries_outside_fourteen_days_do_not_count(tmp_path):
    log = tmp_path / "flaky.log"
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    node = "tests/test_x.py::test_flaky"
    rows = [
        f"{(now - timedelta(days=15)).isoformat()}\t{'a' * 40}\t{node}\n",
        f"{(now - timedelta(days=1)).isoformat()}\t{'b' * 40}\t{node}\n",
        f"{now.isoformat()}\t{'c' * 40}\t{node}\n",
    ]
    log.write_text("".join(rows), encoding="utf-8")

    assert flaky_signals(log, now=now) == ()


def test_slow_suite_boundary_is_over_ninety_minutes_or_budget_exit():
    assert not slow_suite_needed({"duration_seconds": 90 * 60, "exit_code": 2})
    assert slow_suite_needed({"duration_seconds": 90 * 60 + 1, "exit_code": 2})
    assert slow_suite_needed({"duration_seconds": 60, "exit_code": 3})
    assert slow_suite_needed({"duration_seconds": 60, "exit_code": 0, "budget_exceeded": True})


import json

from tests.ghfake import handle_label
from pathlib import Path

from devkit.junit_results import ResultSummary
from devkit.route_signals import route_signals


def summarize_reportlog(path):
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    nodeids = [str(row.get("nodeid") or "") for row in rows if row.get("nodeid")]
    failed = [nodeid for nodeid, row in zip(nodeids, rows) if row.get("outcome") == "failed"]
    files = []
    failures_by_file = {}
    for nodeid in nodeids:
        file_name = nodeid.split("::", 1)[0]
        if file_name not in files:
            files.append(file_name)
    for nodeid in failed:
        file_name = nodeid.split("::", 1)[0]
        failures_by_file.setdefault(file_name, []).append(nodeid)
    return ResultSummary(
        tuple(dict.fromkeys(failed)),
        (),
        tuple(files),
        tuple(sorted(failures_by_file)),
        {key: tuple(values) for key, values in failures_by_file.items()},
        reported_nodeids=tuple(dict.fromkeys(nodeids)),
    )


class FakeGh:
    def __init__(self):
        self.labels = set()
        self.issues = {}
        self.next_number = 1
        self.create_calls = 0
        self.edit_calls = 0
        self.close_calls = 0
        self.reopen_calls = 0
        self.fail = False

    def __call__(self, args, input_text=None):
        if self.fail:
            return {"returncode": 1, "stdout": "", "stderr": "offline"}
        label_result = handle_label(args, self.labels)
        if label_result is not None:
            return label_result
        if args[:2] == ["issue", "list"]:
            label = args[args.index("--label") + 1]
            rows = [issue for (issue_label, _title), issue in self.issues.items() if issue_label == label]
            return {"returncode": 0, "stdout": json.dumps(rows), "stderr": ""}
        if args[:2] == ["issue", "create"]:
            title = args[args.index("--title") + 1]
            label = args[args.index("--label") + 1]
            body = args[args.index("--body") + 1]
            number = self.next_number
            self.next_number += 1
            self.create_calls += 1
            self.issues[(label, title)] = {
                "number": number,
                "title": title,
                "state": "OPEN",
                "url": f"https://example.test/issues/{number}",
                "createdAt": "2026-12-01T00:00:00Z",
                "body": body,
            }
            return {"returncode": 0, "stdout": f"https://example.test/issues/{number}\n", "stderr": ""}
        if args[:2] == ["issue", "edit"]:
            number = int(args[2])
            body = args[args.index("--body") + 1]
            for issue in self.issues.values():
                if issue["number"] == number:
                    issue["body"] = body
                    self.edit_calls += 1
                    return {"returncode": 0, "stdout": "", "stderr": ""}
            return {"returncode": 1, "stdout": "", "stderr": "missing issue"}
        if args[:2] in (["issue", "close"], ["issue", "reopen"]):
            number = int(args[2])
            for issue in self.issues.values():
                if issue["number"] == number:
                    issue["state"] = "CLOSED" if args[1] == "close" else "OPEN"
                    if args[1] == "close":
                        self.close_calls += 1
                    else:
                        self.reopen_calls += 1
                    return {"returncode": 0, "stdout": "", "stderr": ""}
            return {"returncode": 1, "stdout": "", "stderr": "missing issue"}
        return {"returncode": 1, "stdout": "", "stderr": f"unexpected gh args: {args}"}


def report_row(nodeid, outcome="passed", keywords=None):
    return {
        "nodeid": nodeid,
        "outcome": outcome,
        "when": "call",
        "keywords": keywords or {},
        "$report_type": "TestReport",
    }


def write_reportlog(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def write_last_run(state_dir, **overrides):
    payload = {
        "commit": "a" * 40,
        "started_at": 1764547200,
        "duration_seconds": 100,
        "exit_code": 1,
        "budget_exceeded": False,
        "reportlog": str(state_dir / "reportlog.jsonl"),
    }
    payload.update(overrides)
    (state_dir / "last-run.json").write_text(json.dumps(payload), encoding="utf-8")


def fixture_inputs(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    reportlog = state_dir / "reportlog.jsonl"
    flaky = tmp_path / "flaky.log"
    flaky.write_text("", encoding="utf-8")
    write_last_run(state_dir)
    return state_dir, reportlog, flaky


def test_same_nightly_failure_input_twice_opens_only_one_issue(tmp_path):
    state_dir, reportlog, flaky = fixture_inputs(tmp_path)
    write_reportlog(reportlog, [report_row("tests/test_a.py::test_bad", "failed")])
    gh = FakeGh()

    first = route_signals(state_dir=state_dir, summary=summarize_reportlog(reportlog), flaky_log=flaky, repo="example/repo", runner=gh)
    second = route_signals(state_dir=state_dir, summary=summarize_reportlog(reportlog), flaky_log=flaky, repo="example/repo", runner=gh)

    assert not first.errors and not second.errors
    assert gh.create_calls == 1
    assert len(gh.issues) == 1
    issue = next(iter(gh.issues.values()))
    assert issue["title"] == "[nightly] tests/test_a.py"
    assert issue["state"] == "OPEN"


def test_nightly_failure_issue_closes_after_two_consecutive_green_runs(tmp_path):
    state_dir, reportlog, flaky = fixture_inputs(tmp_path)
    write_reportlog(reportlog, [report_row("tests/test_a.py::test_bad", "failed")])
    gh = FakeGh()
    route_signals(state_dir=state_dir, summary=summarize_reportlog(reportlog), flaky_log=flaky, repo="example/repo", runner=gh)

    write_reportlog(reportlog, [report_row("tests/test_a.py::test_bad")])
    write_last_run(state_dir, exit_code=0)
    route_signals(state_dir=state_dir, summary=summarize_reportlog(reportlog), flaky_log=flaky, repo="example/repo", runner=gh)
    issue = next(iter(gh.issues.values()))
    assert issue["state"] == "OPEN"

    route_signals(state_dir=state_dir, summary=summarize_reportlog(reportlog), flaky_log=flaky, repo="example/repo", runner=gh)
    assert issue["state"] == "CLOSED"
    assert gh.close_calls == 1


def test_flaky_and_slow_suite_signals_open_their_labelled_issues(tmp_path):
    state_dir, reportlog, flaky = fixture_inputs(tmp_path)
    write_reportlog(reportlog, [report_row("tests/test_a.py::test_ok")])
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    node = "tests/test_x.py::test_flaky"
    flaky.write_text("".join(
        f"{now.isoformat()}\t{sha * 40}\t{node}\n" for sha in "abc"
    ), encoding="utf-8")
    write_last_run(state_dir, duration_seconds=91 * 60, exit_code=0)
    gh = FakeGh()

    result = route_signals(
        state_dir=state_dir,
        summary=summarize_reportlog(reportlog),
        flaky_log=flaky,
        repo="example/repo",
        runner=gh,
        now=now,
    )

    assert not result.errors
    titles = {title for _label, title in gh.issues}
    assert titles == {f"[flaky] {node}", "[slow-suite]"}
    labels = {label for label, _title in gh.issues}
    assert labels == {"flaky", "slow-suite"}


def test_gh_failures_are_reported_without_raising(tmp_path):
    state_dir, reportlog, flaky = fixture_inputs(tmp_path)
    write_reportlog(reportlog, [report_row("tests/test_a.py::test_bad", "failed")])
    gh = FakeGh()
    gh.fail = True

    result = route_signals(state_dir=state_dir, summary=summarize_reportlog(reportlog), flaky_log=flaky, repo="example/repo", runner=gh)

    assert result.errors
    assert "offline" in result.errors[0]


def test_route_signals_cli_can_execute_directly_from_repo_root():
    import subprocess
    import sys

    result = subprocess.run(
        [sys.executable, "devkit/route_signals.py", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0
    assert "--state-dir" in result.stdout

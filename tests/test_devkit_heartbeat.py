"""Heartbeat persistence and budget interpretation for the spec-179 health check."""

from datetime import datetime, timedelta, timezone

from devkit.heartbeat import (
    append_heartbeat,
    budget_breaches,
    duration_stats,
    parse_agents_budgets,
    read_heartbeats,
)


def test_heartbeat_append_creates_tsv_and_read_round_trips_rows(tmp_path):
    path = tmp_path / "state" / "heartbeat.tsv"
    at = datetime(2026, 12, 4, 1, 2, 3, tzinfo=timezone.utc)

    append_heartbeat("nightly-full", "abc123", 321.4, "pass", path=path, at=at)
    append_heartbeat("worktree-gc", "abc123", 2, "fail", path=path, at=at + timedelta(seconds=5))

    rows = read_heartbeats(path)
    assert len(rows) == 2
    assert rows[0].at == at
    assert rows[0].gate == "nightly-full"
    assert rows[0].commit == "abc123"
    assert rows[0].duration_seconds == 321.4
    assert rows[0].result == "pass"
    assert rows[1].result == "fail"


def test_read_heartbeats_skips_malformed_rows(tmp_path):
    path = tmp_path / "heartbeat.tsv"
    path.write_text(
        "bad-row\n"
        "2026-12-04T00:00:00+00:00\tgate\tsha\tnot-a-number\tpass\n"
        "2026-12-04T00:00:00+00:00\tgate\tsha\t12.5\tpass\n",
        encoding="utf-8",
    )

    rows = read_heartbeats(path)

    assert len(rows) == 1
    assert rows[0].duration_seconds == 12.5


def test_parse_agents_budgets_reads_only_common_command_table(tmp_path):
    agents = tmp_path / "AGENTS.md"
    agents.write_text(
        "## 常用命令\n\n"
        "| 命令 | 用途 | 预算 |\n"
        "|---|---|---|\n"
        "| `make check` | 日常 | ≤2 分钟 |\n"
        "| `make test-fast` | 快层 | ≤5 分钟 |\n"
        "| `make test-full` | 全量 | ≤60 分钟 |\n"
        "| `make push` / `git push` | 推送 | 秒级 |\n"
        "\n## 别的章节\n"
        "这里写 ≤999 分钟 也不是预算表。\n",
        encoding="utf-8",
    )

    budgets = parse_agents_budgets(agents)

    assert budgets["make check"] == 120
    assert budgets["make test-fast"] == 300
    assert budgets["make test-full"] == 3600
    assert "make push" not in budgets
    assert "git push" not in budgets


def test_parse_agents_budgets_accepts_english_common_commands_table(tmp_path):
    agents = tmp_path / "AGENTS.md"
    agents.write_text(
        "## Common commands\n\n"
        "| Command | Purpose | Budget |\n"
        "|---|---|---|\n"
        "| `make check` | daily | ≤2 minutes |\n"
        "| `make full` | full | ≤60 minutes |\n",
        encoding="utf-8",
    )

    budgets = parse_agents_budgets(agents)

    assert budgets == {"make check": 120, "make full": 3600}


def test_duration_stats_uses_last_seven_days_and_reports_median_and_p90(tmp_path):
    path = tmp_path / "heartbeat.tsv"
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    for index, duration in enumerate((100, 200, 300, 400)):
        append_heartbeat(
            "push-gate", "sha", duration, "pass",
            path=path, at=now - timedelta(hours=index + 1),
        )
    append_heartbeat("push-gate", "sha", 10_000, "pass", path=path, at=now - timedelta(days=8))
    append_heartbeat("other", "sha", 10_000, "pass", path=path, at=now)

    stats = duration_stats(read_heartbeats(path), "push-gate", now=now)

    assert stats.count == 4
    assert stats.median_seconds == 250
    assert stats.p90_seconds == 370


def test_budget_breach_uses_agents_budget_and_follows_budget_changes(tmp_path):
    path = tmp_path / "heartbeat.tsv"
    agents = tmp_path / "AGENTS.md"
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    for duration in (100, 200, 300):
        append_heartbeat("push-gate", "sha", duration, "pass", path=path, at=now)
    agents.write_text(
        "## 常用命令\n\n| 命令 | 用途 | 预算 |\n|---|---|---|\n"
        "| `make test-fast` | 快层 | ≤3 分钟 |\n",
        encoding="utf-8",
    )

    breaches = budget_breaches(
        read_heartbeats(path),
        parse_agents_budgets(agents),
        {"push-gate": "make test-fast"},
        now=now,
    )

    assert len(breaches) == 1
    assert breaches[0].gate == "push-gate"
    assert breaches[0].median_seconds == 200
    assert breaches[0].budget_seconds == 180

    agents.write_text(
        "## 常用命令\n\n| 命令 | 用途 | 预算 |\n|---|---|---|\n"
        "| `make test-fast` | 快层 | ≤4 分钟 |\n",
        encoding="utf-8",
    )
    assert budget_breaches(
        read_heartbeats(path),
        parse_agents_budgets(agents),
        {"push-gate": "make test-fast"},
        now=now,
    ) == []

def test_cached_push_gate_runs_are_heartbeats_but_not_budget_samples(tmp_path):
    path = tmp_path / "heartbeat.tsv"
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    append_heartbeat("push-gate", "sha", 0.05, "pass-cached", path=path, at=now)
    append_heartbeat("push-gate", "sha", 0.04, "pass", path=path, at=now)
    append_heartbeat("push-gate", "sha", 200, "pass", path=path, at=now)

    stats = duration_stats(read_heartbeats(path), "push-gate", now=now)

    assert stats.count == 1
    assert stats.median_seconds == 200

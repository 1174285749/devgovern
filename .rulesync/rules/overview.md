---
root: true
targets:
  - '*'
globs:
  - '**/*'
---
# AGENTS.md — devgovern repository contract

devgovern is a technology-neutral AI development-governance kernel in alpha extraction.
Truth sources: `docs/rules/` for the fifteen rules, `devkit.toml` for this repository's
project-side configuration, and `docs/BACKLOG.md` for deferred work. Do not claim Spec 181
maturity until its external/calendar acceptance evidence exists.

## 常用命令

| 命令 | 用途 | 预算 |
|---|---|---|
| `make check` | static governance checks plus fast tests | ≤5 分钟 |
| `make test-fast` | unit/contract tests | ≤3 分钟 |
| `make redline` | tests marked as governance red lines | ≤2 分钟 |
| `make full` | tests plus destructive drills | ≤10 分钟 |
| `make gate` | clean-worktree kernel gate for HEAD | ≤10 分钟 |
| `make doctor` | configuration and kernel-boundary diagnosis | ≤1 分钟 |

## Hard rules

- Kernel runtime code uses only the Python standard library. Project/tool-specific behaviour belongs in `devkit.toml` or project-side scripts.
- Kernel `devkit/*.py` must not contain product names, customer names or technology-stack assumptions; run `make check` before claiming completion.
- Do not weaken protected baselines, redline tests, drills or gate checks without an explicit `Protected-Change-Approved: <reason>` commit trailer.
- Do not commit secrets. Scan output must stay redacted.
- Write operations in production Python files must stay registered in `.devkit/write-registry.toml`.
- Major decisions need an ADR with a non-empty `质询记录`; do not fabricate user approval.
- Do not use `git commit --no-verify`, `git push --no-verify`, stash-dependent workflows or silent destructive cleanup.

## Completion definition

- Ordinary fix or documentation change: `make check` is green.
- Kernel or governance behaviour change: relevant tests and drills are added or updated, `make check` is green, and `make full` is green when drills are affected.
- External/calendar/multi-person acceptance criteria remain open in `docs/BACKLOG.md` until real evidence exists; never mark them complete from a single local session.

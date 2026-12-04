# ADR-0001: Extract the governance kernel as devgovern

Status: accepted for the alpha extraction phase
Date: 2026-12-04

## Context

AuditCore's development governance had become useful enough that keeping it embedded in
one product repository blocked reuse and made the kernel boundary unclear. Spec 181
therefore requires an independent, fixed-version framework repository. The user ruled
that the temporary public name is `devgovern`, the licence is Apache-2.0, the initial
repository may live in the maintainer's personal account, and the kernel continues to
use the Python standard library.

## Decision

Extract only the `devkit/` history from AuditCore into this repository. Package the
distribution as `devgovern`, expose both `devgovern` and transitional `devkit` console
commands, and keep the Python import package name `devkit` during the shadow-transition
phase. Do not claim framework maturity until the Spec 181 acceptance criteria are met.

## 质询记录

- 问：框架名称是否已经最终确定？答：没有；用户裁定暂用 `devgovern`，发布前还要正式查重。
- 问：许可证为什么不是 MIT？答：用户裁定 Apache-2.0，因为它包含更明确的专利授权条款。
- 问：仓库是否先放在组织账号？答：不是；用户裁定先放个人账号，团队试点需要组织能力时再评估迁移。
- 问：内核是否立刻改写为 Go 单文件二进制？答：不改；用户裁定继续用 Python 标准库，安装摩擦有证据后再评估。
- 问：Python 包名是否立刻从 `devkit` 改名？答：暂缓；名称仍未最终定案，且 AuditCore 影子切换需要先降低变量数量。

## Consequences

The extraction history remains reviewable, while new packaging and self-governance can
evolve independently. Keeping the import name temporarily creates a naming mismatch that
must be resolved or explicitly accepted before a 1.0 release.

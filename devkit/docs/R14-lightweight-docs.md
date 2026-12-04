# R14 文档轻量

## 规范

spec 一页、活跃任务不超过上限、完成标准只用日常命令；进度现场生成。

## 机器契约

文档结构检查退出码。

## 演练要求

超重 spec 或超上限任务清单补丁必须失败。

## 来历

重型验收曾被写进日常任务导致无法收口；轻量收口边界见 [ADR-214](../../docs/decisions/214-heavy-acceptance-only-at-checkpoints-machine-enforced.md) 与 [spec 175](../../docs/specs/archive/175-governance-integrity/spec.md)。

## 项目配置边界

内核只读取 `devkit.toml` 中声明的命令、路径、阈值和结果加载器。语言、测试框架、包管理器、项目名、仓库名和项目数据目录不得写进 `devkit/*.py`；技术栈相关适配器放在项目侧。

## 失败语义

契约无法读取或命令无法执行按失败处理，不得静默放行；与人类日历、外部项目或多人协作有关的验收只能登记到清单，不得伪造完成。

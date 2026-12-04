# R2 门禁按重要性分层

## 规范

项目声明 `check`、`redline`、`full` 三条命令；红线不受速度层限制。

## 机器契约

三条命令存在且可执行；红线命令失败即门禁失败。

## 演练要求

破坏红线行为的补丁必须使 `redline` 命令失败。

## 来历

AuditCore 曾把“快”误当“重要”，红线测试被速度层漏掉；红线门禁与信号路由见 [spec 173](../../docs/specs/archive/173-redline-gate-and-signal-routing/spec.md)，工程/产品门禁分离见 [ADR-211](../../docs/decisions/211-engineering-gates-separate-from-product-gates.md)。

## 项目配置边界

内核只读取 `devkit.toml` 中声明的命令、路径、阈值和结果加载器。语言、测试框架、包管理器、项目名、仓库名和项目数据目录不得写进 `devkit/*.py`；技术栈相关适配器放在项目侧。

## 失败语义

契约无法读取或命令无法执行按失败处理，不得静默放行；与人类日历、外部项目或多人协作有关的验收只能登记到清单，不得伪造完成。

# R1 唯一契约入口

## 规范

AGENTS.md 是唯一常驻规则，各 AI 工具入口自动生成。

## 机器契约

`rulesync generate --check` 退出 0

## 演练要求

修改 AGENTS.md 而不同步生成物时，契约检查必须失败。

## 来历

AuditCore 多工具入口漂移和规则重复来自 spec 152 的契约收敛；rulesync 作为通用方案落地见 [spec 178](../../docs/specs/archive/178-generic-tool-adoption/spec.md)。

## 项目配置边界

内核只读取 `devkit.toml` 中声明的命令、路径、阈值和结果加载器。语言、测试框架、包管理器、项目名、仓库名和项目数据目录不得写进 `devkit/*.py`；技术栈相关适配器放在项目侧。

## 失败语义

契约无法读取或命令无法执行按失败处理，不得静默放行；与人类日历、外部项目或多人协作有关的验收只能登记到清单，不得伪造完成。

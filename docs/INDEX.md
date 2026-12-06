# 文档地图（INDEX）

> 现行口径见 [STATUS.md](STATUS.md)。历史文档在 `../archive/legacy_20261206/`，不可引用其中数字。

| 文档 | 内容 |
|---|---|
| [../README.md](../README.md) | 唯一对外说明：数据口径、四层买卖点表、基准、参数验证、已知局限 |
| [STATUS.md](STATUS.md) | 当前状态速查（基准/方案/数据/调度/风险） |
| [V7_STRATEGY.md](V7_STRATEGY.md) | 规则 + 参数证据 + 已否决方向 + 空仓资金 + 已知局限 |
| [V7_PLAYBOOK.md](V7_PLAYBOOK.md) | 实盘操作手册（买/卖/异常处理） |
| [LESSONS_20261206.md](LESSONS_20261206.md) | **优化经验与踩坑清单**（36 条，优先读） |
| [AUDIT_FULL_20261206.md](AUDIT_FULL_20261206.md) | **全项目审查（最新）**：结构图、P1×8 修复、文档更正、买卖点改进 S1~S8 与优先级 |
| [PARAM_S1S5_20261206.md](PARAM_S1S5_20261206.md) | **买卖点改进执行结果**：S4 六条卖点边际贡献、S1/S5 否决数据、S6 可成交性提示、S2 前置检验 |
| [CODE_AUDIT_20261206.md](CODE_AUDIT_20261206.md) | **代码/文档审计（2026-12-06）**：bug 清单+优先级、待决策隐患、项目与买卖点改进建议 |
| [BACKTEST_DETAIL.md](BACKTEST_DETAIL.md) | 逐笔回测明细（脚本生成） |
| [DATA_MANIFEST.md](DATA_MANIFEST.md) | 数据资产清单（脚本生成） |
| [PARAM_OPT_20261206.md](PARAM_OPT_20261206.md) | 参数寻优记录（历史文档：早期口径，判定纪律仍有效） |
| [AUDIT_BUYSELL_20261206.md](AUDIT_BUYSELL_20261206.md) | 买卖点专项审计（历史文档：早期口径，问题清单仍有效） |
| [STRATEGY_AUDIT_20261206.md](STRATEGY_AUDIT_20261206.md) | 全项目审计（历史文档：P0-1 账本泄漏等） |
| [CHANGELOG.md](CHANGELOG.md) | 全部变更与实验流水（按编号，2026-12-06 最新到 171） |
| [../reports/README.md](../reports/README.md) | 实验产物目录说明（只有 4 个文件是现行口径） |
| ../archive/legacy_20261206/ | 旧内核（topdown_v1~v10）、52 份 v7 前历史文档、旧 README、AGENT_ORG |

> 现行唯一内核：`research/rebuild/topdown_v9.py`；唯一参数源：`config/v7.py`；
> 买点规则单一实现：`pick_v7.py`；卖点规则单一实现：`engine/v7_exit.py`；
> 层表单一来源：`engine/v7_layers.py`（`gen_strategy_tables --check` 校验）。
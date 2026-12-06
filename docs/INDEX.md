# 文档地图（INDEX）

| 文档 | 内容 |
|---|---|
| [../README.md](../README.md) | 唯一对外说明：数据口径（前复权）、策略、基准（毛/净）、参数验证状态 |
| [STATUS.md](STATUS.md) | 当前状态速查（基准/数据/调度/风险） |
| [V7_STRATEGY.md](V7_STRATEGY.md) | 规则 + 参数证据 + 已否决方向 + 空仓资金研究 |
| [V7_PLAYBOOK.md](V7_PLAYBOOK.md) | 实盘操作手册（买/卖/异常处理） |
| [BACKTEST_DETAIL.md](BACKTEST_DETAIL.md) | 逐笔回测明细（脚本生成） |
| [DATA_MANIFEST.md](DATA_MANIFEST.md) | 数据资产清单（脚本生成） |
| [PARAM_OPT_20261206.md](PARAM_OPT_20261206.md) | 参数寻优记录（分层小网格 / 采纳纪律 / 随机安慰剂） |
| [STRATEGY_AUDIT_20261206.md](STRATEGY_AUDIT_20261206.md) | 全项目审计（P0-1 账本泄漏 / 成本口径 / 状态与证据） |
| [AUDIT_BUYSELL_20261206.md](AUDIT_BUYSELL_20261206.md) | **买卖点专项审查**（bug 清单 / 9 种买点对照 / 止损两口径 / 概念层 / 分钟级 / 空仓资金探讨） |
| [AGENT_ORG.md](AGENT_ORG.md) | 两套调度/Agent 组织说明（历史，仅参考） |
| [CHANGELOG.md](CHANGELOG.md) | 全部变更与实验流水（按编号） |
| ../archive/legacy_20261206/ | 旧内核（topdown_v1~v10）、52 份 v7 前历史文档、旧 README |

> 现行唯一内核：`research/rebuild/topdown_v9.py`；唯一参数源：`config/v7.py`。
> 对外只引用**净额**（往返 0.3691%）与**最新基准 107 笔 / +1047.82% 毛 / +672.76% 净 / 26.37%**。

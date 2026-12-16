# 同群优先与买卖点研究

**暂停于 2026 年 12 月 16 日 07:36（上海）**。[阶段报告](../RESULTS.md)及[暂停清单](../PAUSED.md)记录了本轮可用结果和未完成项。各试验方案文件保留起草时点，文中的计划不代表均已执行。

| 要核对的内容 | 先读 | 实现 |
|---|---|---|
| 零费用、三项综合评价、切换时点 | [比较口径](ZERO_PROTOCOL.md) · [综合评价](COMBINED.md) | [账户指标](metrics.py) · [比较](combined.py) |
| 风险池与历史成分缺口 | [解禁及立案](GUARDED.md) · [多头日缺口](OBSERVED_BULL.md) | [双时点排除](strict_cross.py) · [公告补充](guarded.py) · [异源对照](observed_bull.py) |
| 同群强度和业务证明 | [分支证据条件](BRANCH_EVIDENCE.md) | [逐日归属](lagged.py) · [原文、日期与金额](filing_verify.py) |
| 双分支开关及退出 | [切换试验](SWITCHING.md) · [两侧约束](WITNESS_EXTENSION.md) | [信号与排序](recipes.py) · [交叉退出](decision_cross.py) |
| X66_1_0 对规则变化的敏感性 | [单项](WITNESS_ROBUSTNESS.md) · [多项](WITNESS_INTERACTIONS.md) | [窗口](witness_windows.py) · [联动变化](witness_joint.py) |
| A21337 及 A21774 的选取与核验 | [参照价](WITNESS_ANCHORS.md) · [追加验证封存](ANCHOR_EXTENSION.md) | [选择](anchor_train.py) · [逐日对账](anchor_accounts.py) · [接续](anchor_extension.py) |

原始含费假设在[上一级说明](../README.md)。零费用阶段以 W 的同池历史账户为主。原部署 96 笔、研究重跑 92 笔、追加核验和实盘分别保管。只读汇总使用 [stage_report.py](../stage_report.py)，不加载线上选股或发送入口。

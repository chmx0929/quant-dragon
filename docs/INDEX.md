# 维护索引

本机默认 `a21337_gh45`，指纹 `75dd355ac6ba1a83`。18 日基准的首份计划已封存，2026-12-21 起常规执行。先读[当前状态](STATUS.md)和[项目约定](../AGENTS.md)。

| 工作 | 入口 |
|---|---|
| 核对 GH45 首跑、晨核和原始摘要 | [生产验收](A21337_PRODUCTION.md) · [18 日漏斗](GH45_FUNNEL_20261218.csv) · [核账](../online/a21337/gh45/chain.py) |
| 看今天的任务和异常处理 | [执行交接](A21337_HARNESS.md) · [飞书与持仓](A21337_FEISHU.md) |
| 理解分支、市场、仓位和卖点 | [完整规则](A21337_STRATEGY.md) · [配置](../config/a21337_gh45.py) · [信号与预算](../online/a21337/gh45/strategy.py) · [持仓与资金](../online/a21337/gh45/account.py) · [退出](../online/a21337/gh45/exits.py) |
| 历史表现与数据边界 | [验证和风险](A21337_VALIDATION.md) · [GH45 离线包](../tests/gh45/README.md) · [v4 离线包](../tests/release/README.md) |
| 查 v4 当时的首跑和飞书更正 | [2026-12-19 核验](A21337_V4_AUDIT.md) · [v4 原漏斗](A21337_FUNNEL_20261218.csv) · [逐笔证据](A21337_V4_TRADES_REVIEW.csv) |
| 查数据与磁盘清理记录 | [数据清单](DATA_MANIFEST.md) · [空间与归档](ARTIFACTS.md) |
| 区分本机入口和其他工具 | [命令索引](../scripts/README.md) · [项目边界](PROJECTS.md) |

## 选定 GH45 之前的研究

以下文档按研究当时保留。文中的“线上 v4”和待开发说明均是当时状态。现行任务只读上方 GH45 规则和执行交接。

| 研究问题 | 原始记录 |
|---|---|
| 核对市场状态切换的研究结果 | [2026-12-19 离线对比与成交反证](../research/regime_v4_20261219/README.md) |
| 核对到期卖价与动态仓位 | [R25 与 D20 分年度回放](../research/auction_v4_20261219/README.md) · [成交与过拟合核查](../research/auction_v4_20261219/ROBUSTNESS.md) · [换股和时机检验](../research/auction_v4_20261219/CHALLENGE.md) |
| 核对五日高板、剔新及年度胜率 | [三方案与简化对照](../research/board_v4_20261220/README.md) · [剔新逐笔归因](../research/board_v4_20261220/MECHANISM.md) · [前视、过拟合与成交压力](../research/board_v4_20261220/ROBUSTNESS.md) |
| 核对成熟股梯队与注册制后表现 | [分年度比较](../research/ladder_v4_20261220/README.md) · [市场信号与交易规则](../research/ladder_v4_20261220/METHOD.md) · [成交、归因与过拟合](../research/ladder_v4_20261220/EVIDENCE.md) |
| 对照 W 仓位、报价和卖点移入 D2 的效果 | [注册制后与年度表](../research/d2w_v4_20261220/README.md) · [规则与寻优](../research/d2w_v4_20261220/METHOD.md) · [成交、集中度和偏差](../research/d2w_v4_20261220/EVIDENCE.md) |
| 核对单位风险收益和多仓机会 | [研究结论](../research/multi_v4_20261220/README.md) · [分年度及等波动](../research/multi_v4_20261220/ANNUAL.md) · [仓位和委托](../research/multi_v4_20261220/METHOD.md) · [成交、个股依赖和过拟合](../research/multi_v4_20261220/EVIDENCE.md) |
| 比较独立双单仓与原均衡组合 | [研究结论](../research/duo_v4_20261220/README.md) · [逐年比较](../research/duo_v4_20261220/ANNUAL.md) · [同风险与成交压力](../research/duo_v4_20261220/RISK.md) · [两侧资金和买卖规则](../research/duo_v4_20261220/METHOD.md) · [个股依赖与过拟合](../research/duo_v4_20261220/EVIDENCE.md) · [复算](../research/duo_v4_20261220/REPRODUCE.md) |
| 核验领涨六日依赖、错期和分批卖出 | [研究结论](../research/exit_v4_20261220/README.md) · [逐年对照](../research/exit_v4_20261220/COMPARE.md) · [买卖与资金](../research/exit_v4_20261220/METHOD.md) · [寻参](../research/exit_v4_20261220/SEARCH.md) · [分批和时间重选](../research/exit_v4_20261220/JOINT.md) · [风险证据](../research/exit_v4_20261220/SOURCES.md) · [复算](../research/exit_v4_20261220/REPRODUCE.md) |
| 关闭主动换股，验证续持天数和资金分配 | [选择摘要](../research/renewal_v4_20261220/finalists/README.md) · [24 组年度比较](../research/renewal_v4_20261220/finalists/ANNUAL.md) · [成交与可靠性](../research/renewal_v4_20261220/finalists/EVIDENCE.md) · [研究阶段交接建议](../research/renewal_v4_20261220/finalists/HANDOFF.md) · [上轮分年速览](../research/renewal_v4_20261220/independent_exit/COMPARE.md) · [总览](../research/renewal_v4_20261220/README.md) · [年度对照](../research/renewal_v4_20261220/ANNUAL.md) · [买卖规则](../research/renewal_v4_20261220/RULES.md) · [续持及拆单](../research/renewal_v4_20261220/DEPENDENCE.md) · [竞价、漏单和风险](../research/renewal_v4_20261220/RISK.md) · [过拟合与寻参](../research/renewal_v4_20261220/VALIDATION.md) · [退出不读新首名](../research/renewal_v4_20261220/independent_exit/README.md) · [复算](../research/renewal_v4_20261220/REPRODUCE.md) |
| 核验持仓强弱、动态换股和可用现金 | [结论和两种估价](../research/rotation_v4_20261220/README.md) · [全部年度](../research/rotation_v4_20261220/complete_annual.csv) · [买卖规则](../research/rotation_v4_20261220/APPROACH.md) · [续持和分批](../research/rotation_v4_20261220/HOLDING.md) · [换与不换](../research/rotation_v4_20261220/DECISIONS.md) · [时间与调拨归因](../research/rotation_v4_20261220/ATTRIBUTION.md) · [竞价复核](../research/rotation_v4_20261220/AUCTION.md) · [风险和错单](../research/rotation_v4_20261220/RELIABILITY.md) · [寻参](../research/rotation_v4_20261220/SEARCH.md) · [复算](../research/rotation_v4_20261220/REPRODUCE.md) |

# 策略研究

> 2026-12-17 起选股入口使用 [A21337 同群限价版](../docs/A21337_STRATEGY.md)。[全池寻优](a21337/README.md)和[早期概念研究](p01/business_grid/README.md)均为离线证据，P01 已归档。

研究区负责提出、验证或否决交易假设。当前的[线上入口](../online/README.md)独立生成模型计划。[研究目录](registry.py)登记验证和归档状态，不控制任何外部任务。

## 继续验证

P01 的[业务概念、同群优先与双分支买点](p01/business_grid/RESULTS.md)已于 2026-12-16 暂停。[本地看板](../artifacts/p01_business_replacement_20261215/stage/index.html)支持查看四套方案及逐笔明细，[断点](p01/business_grid/PAUSED.md)单独记录，未改变线上归属。

| 研究方向 | 当前问题 | 下一步需要的证据 |
|---|---|---|
| [概念角色](concept_roles/README.md) | 历史同涨群的角色能否复用，真实成分与价格联动有多大差别 | [同轮多角色](concept_roles/rotation/README.md)第 6 项未通过。独立回稳策略、原主表均衡及周五缩量均属事后探索。盘中仅验证成员和成交 |
| [A21337 限价验证](a21337/validation/README.md) | 核对执行时钟、现金、真实价格边界和跨期表现 | [结果与风险](../docs/A21337_VALIDATION.md)，保留独立的模型、旧开盘假设及邻域对照，研究结果不能用于补写正式档案 |
| [A21337 同群](a21337/README.md) | 观察固定规则是否能在新日期保留历史表现 | 对照全池排名、锁定信号、晨核和模型退出，区分样本内结果与逐年重选。P01 研究仅作[历史复核](p01/README.md) |

## 查入口

在项目根运行。前四条只读。最后一条会更新本机离线看板。

```powershell
python -m research
python -m research --all
python -m research.concept_roles
python -m research.p01.roles
python -m research.dashboard
```

- `python -m research --json` 仅返回继续验证的项目。加 `--all` 包含结项及追踪状态。`python -m online` 查看真正运行的档案。
- [全项目交互式回测看板](../artifacts/backtests/dashboard.html)及[使用说明](dashboard/README.md)汇总可核对的曲线、事件、原表与已撤回结论。看板不触发交易或采集。
- [主观想法工具](subjective/README.md)支持手选日期与股票、按条件筛选的 JSON 试验。旧的日线核心票研究保留在 `subjective/corelab/`，盘中历史数据和展示库保留在 `theme_intraday/`。两者的选股研究由概念角色统一管理。通用工具本身不占一个研究方向。
- [研究约束](../docs/RESEARCH_GOVERNANCE.md)适用于所有方向。2026 年已参与选参，2027 年起封存。保持假设、选择、复核和事后分析可区分。不要将回测持仓当成当前计划。

## 仅供追踪或复查

[结项依据与经验](LESSONS.md)记录每一批淘汰的原因、证据与恢复历史源码的位置。以下项目不进入默认研究列表。

| 方向 | 处理方式 | 保留边界 |
|---|---|---|
| [尾盘回马枪 H01](huimaqiang/README.md) | 停止选参 | 纸面扫描和修正后回放 |
| [博主推荐](blogger/README.md) | 仅追踪 | 时间戳、去重、结算与历史样本对照 |
| [Codex 自主策略](discovery/README.md) | D01、D02 已结项 | 冻结复现和失败分段 |
| [盘中每10分钟扫描回测](p01/INTRADAY_SCAN_FUNNEL.md) | 不接入，仅研究 | 每日收盘选候选、次日9:40起每10分钟首次触发买入；全扫描+125.7%/18.3%，弱于10:00确认+209.3%/18.0%；9:40-9:50触发占57% |
| [保留多头+趋势向上回测](p01/TREND_UP_FUNNEL_BACKTEST.md) | 不接入，仅研究 | 只加ETF MA7向上最好+226.0%/18.0%；个股+ETF都加上行变差；期货未测；16组样本内 |
| [筹码分布替代多头回测](p01/CHIP_FUNNEL_BACKTEST.md) | 不接入，仅研究 | 个股筹码可得；ETF/期货自身筹码无，用板块成分聚合；未改善（最好+162.6%/31.8% vs 基准+179.3%/23.1%） |
| [T-1收盘漏斗回测](p01/TEN_AM_PREV_CLOSE.md) | 不接入，仅研究 | T-1收盘全条件、T开盘买；整体弱于10:00版；N=1.5 T+3无门-9.5%/加门+18.0%；N=1.8加门+89.8%/26.3%但年度集中 |
| [10:00 漏斗回测](p01/TEN_AM_FUNNEL_BACKTEST.md) | 不接入，仅研究 | 2024–2026；MA + 行业ETF MA + 昨日破MA7/10:00收回 + 10:00量能N；零费用；无期货、ETF非AUM |
| [P01业务相关过滤研究](p01/BUSINESS_ELASTIC_250.md) | 不接入，仅留档 | 388概念业务弹性票、346业务概念门回测、3888组寻参；业务硬门槛无提升；非PIT；见 [扩展回测](p01/BUSINESS_388_BACKTEST.md) / [诊断](p01/BUSINESS_388_BACKTEST_DIAGNOSIS.md) / [寻参](p01/BUSINESS_388_GRID.md) |

## 其余目录按用途查找

| 位置 | 保留用途 |
|---|---|
| `rebuild/`、`frontier/` | P01 回放内核与历史参数试验。标准入口为 [p01_timing](rebuild/p01_timing.py) |
| `subjective/`、`theme_intraday/` | 日线冻结试验、主观想法工具、成分与周更展示的原始资料。回放和解释先查[概念角色](concept_roles/README.md) |
| `contest/`、`cross_platform/`、`*_distill/`、`up_radar/` | 博主旧样本、采集工具、规则来源和对照。不能合并计算现行微博台账胜率。部分脚本会联网 |
| [selection_lab/](selection_lab/README.md)、`institutional/`、`legacy/` | 共享输入、旧选股研究、机构模型与技术形态对照。保留的源码不代表在研候选 |
| `factor_lab/`、`magic_formula/` | 因子及价值研究的否决报告与留存数据 |
| `dashboard/` | 本地交互回测工具。读取证据，写入 `artifacts/backtests/` |

其余资料见[文档地图](../docs/INDEX.md)。`selection_lab/` 等目录混有被线上和研究共用的行情及映射，不能整目录清空。数据路径与工作区隔离见[运行边界](../docs/PROJECTS.md)。

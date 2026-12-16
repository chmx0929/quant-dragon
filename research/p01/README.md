# 策略研究 · P01 改进

> 2026-12-16：P01 已归档（tag p01-peer-12-4-19-final）。A21337 为迁移目标，但生产引擎尚未完成；研究见 [business_grid](business_grid/README.md)，生产化见 [docs/A21337_PRODUCTION.md](../../docs/A21337_PRODUCTION.md)。

[线上入口](../../online/README.md)决定现行策略。这里对 P01 做历史归因、敏感性分析与单项改进验证。研究结论不能自动更新 `config/v7.py`。

## 业务概念替换试验

**2026-12-16 已暂停**　[阶段结论和规则](business_grid/RESULTS.md) · [五个起点的交互看板](../../artifacts/p01_business_replacement_20261215/stage/index.html) · [研究模块](business_grid/discovery/README.md) · [暂停清单](business_grid/PAUSED.md)

最新零费用对照使用同一份历史风险排除。沿用原买卖点时，仅替换成 323 个概念及同群优先规则落后于线上。另行调整行情开关和两套买卖点后，A21337 值得复核。早期回撤、选参偏差及历史成分缺口仍影响结论。原部署保持不变。

### 首轮含费对照

[同概念同群及主营证据对照](business_grid/README.md) · [有限网格与检验约定](business_grid/PROTOCOL.md) · [按参数编号复算](business_grid/REPLAY.md)

原 346 个业务名称清理、合并为 323 个独立指数，不补足。沿用 12/4/19 时，要求同一概念内有有效价格同伴，并按已披露的主营分项或同概念收入领先地位筛选，84 笔净收益 −6.60%，最大回撤 37.07%。保留现行部署。重选买卖参数及个股条件的收益单独列为历史探索。

## 角色单仓交接

本地目标为 [价格联动 12/4/19 单仓](../../docs/P01_ROLES_RELEASE.md)，`p01_peer_12_4_19`。原价、当日因子、时点成员、角色及全部订单核验见 [verify_online.py](verify_online.py)。`python -m research.p01.verify_online` 在本地验收目录输出逐日结果。下文的原 P01 指 `p01_net`，研究档案中以前建议优先纸面观察的版本不改变本次选择。

## 与概念角色联合验证

[完整报告](roles/README.md) · [保留原价格条件与各项贡献](roles/EFFECTS.md) · [避弱与优先排序的增量](roles/FILTERS.md) · [复算与参数查询](roles/REPLAY.md) · [同期同费对照](../../artifacts/role_lab_20261213/verified/同期同费对照.csv)

前 1 至 120 日历史核心股优先的第 7 项已否决。仅把“龙头均未封板”追加到原卖点时，固定原账户买入，61 笔改变离场日的交易平均少赚 0.23 个百分点。若保留原 P01 的价格条件，仅加避弱并替换普通卖点，价格库为 112 笔、+143.72%、回撤 61.31%。原研究另列纸面对照 `--extra 0 4 19`。沿用 P01 的逐日行业和可见概念门及排序。信号日涨幅大于 5.5% 且不超过 9.5%，信号收盘时避开同轮弹性或小弟走弱的候选，次日开盘涨幅须低于 +3%。持有后用相同的走弱标准替换普通卖点，保留最高可比收盘回撤 5% 与第 4 日到期及原有情绪豁免。收盘判弱、下一开盘尝试成交。任一组剔除本股后至少两只有效，至少六成下跌且等权平均涨幅 ≤ −1% 即算弱，走弱退出不受情绪豁免。

2022-01-04 至 2026-12-04 同费，价格联动避弱单仓 94 笔、净胜率 57.45%、累计 +1,069.85%、回撤 25.70%。三仓 218 笔、净胜率 53.67%、累计 +274.61%、回撤 11.64%。不额外避弱的主例 `0/0/19` 单仓 99 笔、+813.93%，三仓 226 笔、+301.16%。同群强优先并避弱 `12/4/19` 单仓 +1,255.99%，对建库方式更敏感。三者均见过 2026 年数据，受多次选参、补采行业与开盘成交假设影响。上述数字均为历史研究。单仓 12/4/19 有独立的本地执行引擎。`python -m research.p01.roles --signal 20220114` 可查两种避弱单仓当晚的候选和拟单。

## 原有单项假设

在原有条件上增加**信号日收盘涨幅不超过 9.5%**。已有的次日高开放弃线检查的是下一交易日的开盘价，两者时点和分母不同。`no_limit` 是这个研究变体的旧文件名。

2022-01-04 至 2026-12-04，往返统一 0.36908%，不预支卖款。标准规则 114 笔，净胜率 41.23%，累计 +10.31%，日净值最大回撤 70.64%。新增条件后 86 笔，净胜率 47.67%，累计 +90.74%，最大回撤 32.64%，剔除最佳 3 笔后为 −6.47%。同期 20 个季度只有 10 个改善。更换开盘换仓假设后改善幅度缩小，证据不足以改动正式档案。

[本机对照与压力测试](../../artifacts/further_20261212/README.md) · [候选回放](../../artifacts/further_20261212/p01/no_limit.json) · [看板详情](../../artifacts/backtests/dashboard.html#page=study&id=p01-no_limit)

## 10:00 漏斗回测（2024–2026）

[BUSINESS_388_GRID.md](BUSINESS_388_GRID.md) 之外的新研究：按每个交易日 10:00 数据，五层漏斗（选股池/主板非ST/风险 → 个股 MA7>MA28>MA56 → 行业 ETF MA → 昨日收盘<MA7 且 10:00>MA7 → 10:00 预估成交额 ≥ 前5日均额×N），买入 10:00 价，持有 1/2/3 日按开盘/收盘卖出；按市值和 N=1.2/1.3/1.4/1.5 等分层统计胜率、单笔均值、组合累计与回撤。报告见 [TEN_AM_FUNNEL_BACKTEST.md](TEN_AM_FUNNEL_BACKTEST.md)；T-1收盘+次日开盘买对照见 [TEN_AM_PREV_CLOSE.md](TEN_AM_PREV_CLOSE.md)；筹码替代多头对照见 [CHIP_FUNNEL_BACKTEST.md](CHIP_FUNNEL_BACKTEST.md)；保留多头+趋势向上见 [TREND_UP_FUNNEL_BACKTEST.md](TREND_UP_FUNNEL_BACKTEST.md)；盘中每10分钟扫描见 [INTRADAY_SCAN_FUNNEL.md](INTRADAY_SCAN_FUNNEL.md)；加“前一日涨停≥50”对照见 [TEN_AM_FUNNEL_LIMIT50.md](TEN_AM_FUNNEL_LIMIT50.md)，脚本 [ten_am_funnel_backtest.py](ten_am_funnel_backtest.py)，数据 artifacts/ten_am_funnel_20261216/。零费用、未计涨跌停/停牌/容量；无期货数据，ETF 沿用现有行业代表映射（非 AUM 重选）。

## 业务相关过滤研究（2026-12-15，未接入）

把同花顺388概念按“同群相关→业务相关→同群弹性”过滤（剔除ST/摘帽/次新/自贸区/区域/指数/控股/创投/高股息等42个非业务概念），得到346个业务概念，并做业务弹性票、区间走势和P01回测。**结论是业务相关硬门槛没有提升P01，均未接入线上，P01未改。**

- 业务相关弹性票与图：[BUSINESS_ELASTIC_250.md](BUSINESS_ELASTIC_250.md)；数据 distillation/analysis/business_elastic_250/；
- 96笔原回放叠加业务过滤：[BUSINESS_BACKTEST.md](BUSINESS_BACKTEST.md)（业务过滤未触发，结果与基线相同）；
- 346业务概念门/业务过滤扩展回测：[BUSINESS_388_BACKTEST.md](BUSINESS_388_BACKTEST.md)（A 70笔/+475.05%、B 61笔/+190.44%，均低于基线96笔/+1255.99%；补7个缺失指数后不变）；
- 变差原因：[BUSINESS_388_BACKTEST_DIAGNOSIS.md](BUSINESS_388_BACKTEST_DIAGNOSIS.md)（过滤掉基线大赢家、概念门滞后、业务过滤筛掉跨界弹性票、仓位/交易下降、收益高度集中）；
- 全维度叉乘寻参：[BUSINESS_388_GRID.md](BUSINESS_388_GRID.md)（3888组，B最好+348.46%/回撤28.64%，基线+1255.99%/21.62%；基线全面胜出）；
- 脚本：business_filter.py、build_business_elastic.py、business_backtest.py、business_388_backtest.py、diagnose_388_backtest.py、business_388_grid.py；产物 artifacts/p01_business_*；
- 限制：成员/业务/市值/概念内龙头均为2026-12当前快照，历史回测存在前视；均不能作为上线依据。

## 核对入口

- [标准回放](../rebuild/p01_timing.py)和[底层内核](../rebuild/topdown_v9.py)按[时点说明](../../docs/P01_TIMING.md)使用。标准口径、同开盘换仓和含事后名单的 156 笔冻结口径必须分开。
- `attr_*.py` 集中保存归因和旧参数试验，结果可能基于事后名单或旧的持仓规则。[破均线](attr_break_ma5.py)、[排序选择](attr_rank_choice.py)、[持有期](attr_hold_grid.py)、[账户停机](attr_kill_switch.py)均不能替代完整逐日回放。运行前查看脚本的数据源和输出，部分命令会重写 `reports/`。
- `python -m research.p01.attr_doctor_parity` 用于原生冻结口径的历史兼容性复查。缺少缓存时可能启动重跑。旧模块名 `research.attr_doctor_parity` 继续有效。

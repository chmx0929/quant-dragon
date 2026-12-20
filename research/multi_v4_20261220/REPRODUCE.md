# 离线检查与表格说明

[研究结论](README.md) · [年度表](ANNUAL.md) · [策略细节](METHOD.md) · [反证](EVIDENCE.md) · [低相关复核](CORRELATION.md) · [历史数据限制](../../docs/A21337_VALIDATION.md)

## 执行

在 Windows 项目根目录 `E:/quant-dragon` 使用项目 Python。不要用优化模式关闭断言。以下命令只做研究，既不触发正式任务，也不写历史账或飞书。建议按列出顺序检查。

```powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -m research.multi_v4_20261220 --check-report
& $p -B -m research.multi_v4_20261220
& $p -B -m research.multi_v4_20261220 --appendix
& $p -B -m research.multi_v4_20261220 --correlation
```

第一条不重跑寻优，验证计划指纹、各表完整性、年度复利、资金、同股合并与归因，并重建年度文档对照。后三条分别验证主研究、组合附加试验、低相关与极值试验。每次重放在项目 tmp 下新建独立目录，从本机原件恢复面板，固定 10 个 Numba 线程和单线程 BLAS。结束自动释放临时目录。正式输入与过往证据均只读。默认逐表对照已封存版本，只有显式使用 `--export` 并给出本研究下尚不存在的直接子目录才导出，已有目录不能覆盖。

本研究依赖项目现存原件及五个较早研究的离线代码，尤其是[输入重建](../auction_v4_20261219/reproduce.py)、[历史面板](../regime_v4_20261219/panel.py)、[历史价格](../board_v4_20261220/prices.py)、[分钟证明](../ladder_v4_20261220/minutes.py)、[基准复核](../d2w_v4_20261220/REPRODUCE.md)。主研究从行情和时点数据重放，旧结果只作交叉检查。附加试验读取已封存的静态和分期参数与委托清单进行复核。低相关试验另核原候选上界和 S 与 W 固定组合。线上系统不反向依赖研究目录。三份清单合计 110 张表、649,411 行。最后一条还从新增网格复核[极值及相邻阈值](HIGHS.md)，该文档用实际交易重建。

另在第一条命令内根据三组归档日账重新生成[空仓留现表](RESERVE.md)并逐字核对。[规则](RESERVE_PLAN.md)是在前述各项试验之后确定的。可单独调用 [reserve.evaluate()](reserve.py) 读取 17 个账户、原设置与 6 个留现设置、全段及 4 个年度的 595 行数据。它不写入旧清单，也不增加网格试验次数。

## 怎样查表

[主研究清单](results/manifest.json)、[附加清单](extra/manifest.json)、[低相关清单](correlation/manifest.json)列出行数、存放位置和每个 CSV 原文的 SHA-256。表格用 UTF-8 BOM，数值保留至 12 位有效数字。place 为点的可直接打开，其他在同目录的 detail.zip 中，按解压后的原文对照。清单不存数百万个候选的全部日账，完整网格由源代码确定并可复算，保留筛选摘要、入选点与账户证据。

| 任务 | 文件与字段 |
|---|---|
| 读年度表 | [annual](results/annual.csv) 查单账户，[duo](results/duo.csv) 查双账户，[cuts](results/cuts.csv) 查对应删减、冻结及重选，[lean](extra/lean.csv) 查限额和无振幅对照，[cor_annual](correlation/cor_annual.csv) 与 [cor_pair](correlation/cor_pair.csv) 查低相关试验。origin 是独立起点，year=0 为整段，year>0 为该年。双账户主对照筛选 part=0.5、reset=True |
| 读收益 | win 为正收益平仓比例，w / n 分别为胜笔与平仓笔数。gain 为该行时段收益，cumulative 为从账户起点累计至当年末。dd 为收盘最大回撤正值。vol 是年化波动，mean_gross 为日均股票市值占净值比例，multi 为持有至少两个不同证券的收盘天数。小数以 1 表示 100% |
| 读均衡组合 | [组合交易](results/duo_trades.csv) 和 [对数贡献](results/duo_contribution.csv) 选 MixAll+MixSolo。[每份成交](extra/order_legs.csv) 中 leg_id 表示账户，position 区分主次，leg 的 0 / 1 为领涨 / 突破。bid、paid、ask、exit_price 分别为买限、成交买价、最后卖限和成交卖价，单位分。weight_total 是占前收组合净值的实际投入，stock 为该份个股复权收益 |
| 读委托 | [逐份报价](extra/order_quotes.csv) 中 side 的 0 / 1 为买入 / 卖出，px 为零是未成交尝试，opening 表示当日具备严格开盘穿价，direct 为 2025-01-16 起直接开盘证据，depth 是严格穿价分钟线根数，负数为缺证。按 tag、signal 和 symbol 与成交表连接，未成买单只有委托记录 |
| 检查资金 | [主压缩包](results/detail.zip) 内 ledger、duo_ledger、cut_ledger 为逐日汇总。nav、cash、used、release 依次为净值、现金、买入支出、卖出回款。双账户的 orders 按委托份数，bought、sold、won 和 held 按合并口径，主次仓拆分请查各自订单。开盘前预算不能用当日卖款。对方已有同股时禁止新增，发生拦截的统计以 conflicts 及实际成交为准 |
| 追溯选择 | [参数](results/policy.csv)、[主网格](results/selection.csv)、[联动](results/linked.csv)、[主次仓配对](results/linked_pairs.csv) 和 [低相关选择](correlation/cor_picks.csv)。压缩包内另有 priority、factor_grid、filters、second、bootstrap、by_quarter 等。申报信号的 effective 只管当晚新单，旧持仓沿用开仓时规则 |
| 检查个股依赖 | [补充仓边际值](extra/incremental.csv)、[原机会剔除](extra/absent.csv)、[双账户共同故障](results/duo_joint.csv)、[低相关反证](correlation/cor_removed.csv)。[附加压缩包](extra/detail.zip) 内 subsets 的 mask 从低位到高位依次保留 incremental 的 bit 所指机会。fixed 固定其余机会，natural 允许替代。windows 表仅用于起点与缺单检验 |
| 重放顺序 | [快速账户](engine.py)和[独立逐仓实现](audit.py)核对，[组合合并](blend.py)与[配对压力](paired.py)再核对。[逐日截断](timing.py)、[附加组合](companion.py)及[最差漏单](resilience.py)逐层验证。表格只读核对见 [checks.py](checks.py) |

## 试验顺序

[主网格](PLAN.md) → [主次仓](EXTENSION.md) → [附加风险因子](RISK_PLAN.md) → [联动](JOINT_PLAN.md) → [两侧资金](MIX_PLAN.md) → [配对删减](CHECK_PLAN.md) → [补充买入子集](MARGINAL_PLAN.md) → [相关性和漏单](CORRELATION_PLAN.md) → [固定对照](CONTROL_PLAN.md)。

这些文件记录每阶段可见的前期结果及判断方法。指纹能检出之后的内容变更，不能证明事先注册或历史独立。新的研究文件不会被线上选股、仓位或持仓加载。

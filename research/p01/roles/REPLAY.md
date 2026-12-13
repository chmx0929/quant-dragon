# 行情角色研究的查询与复算

[研究结论](README.md) · [建库与独立选股](../../concept_roles/rotation/README.md) · [事先约定](../../concept_roles/rotation/PROTOCOL.md) · [补充联动约定](PLAN.md) · [固定买点再交叉](CONDITIONAL.md) · [避弱与优先](FILTERS.md) · [原价格条件和贡献](EFFECTS.md)

本页针对 2026-12-13 的本机快照。线上 P01 不读这些文件。查询和重跑是两件事。任何历史账户都不代表次日拟单。不要据此更新线上选股程序、影子账户、飞书表或调度任务。

## 日常查询只读入口

在项目根目录，用本项目 Python 环境执行。`--check` 会顺序读取归档文件并计算哈希。无行情或缺研究输出时不能还原报告，不能把缺失计成零。

```powershell
python -m research.p01.roles
python -m research.p01.roles --check
python -m research.p01.roles --slice 2025
python -m research.p01.roles --slice recent47
python -m research.p01.roles --slice reset-short
python -m research.p01.roles --find "跟随弱" --slice reset-review
python -m research.p01.roles --rules
python -m research.p01.roles --grid 0 0 1 --source peer
python -m research.p01.roles --grid 0 4 19
python -m research.p01.roles --day 20220107 --case orig-peer-0-4-19
python -m research.p01.roles --grid 0 25 19 --mode standard --window 1-120
python -m research.p01.roles --local 5.5 9.5 3 19 --source peer
python -m research.p01.roles --extra 0 4 19
python -m research.p01.roles --extra 12 4 19 --source theme
python -m research.p01.roles --signal 20220114
python -m research.p01.roles --signal 20220822 --source peer
python -m research.p01.roles --find cond-peer-0-4-19-1 --slice reset-review
python -m research.p01.roles --day 20220107 --case cond-peer-0-4-19-1
python -m research.p01.roles --opportunity 19
python -m research.p01.roles --opportunity 1 --source theme
python -m research.p01.roles --grid 9 1 45 --mode no_concept --source peer --window 0-120
python -m research.p01.roles --grid 9 1 45 --mode no_concept --source theme --window 0-120
python -m research.p01.roles --day 20220107 --case linked-peer-1
python -m research.p01.roles --code 600131 --case linked-peer-1
python -m research.dashboard --check
```

- `--grid` 的数字依次为候选、买点和卖点编号。`0 0 1` 为原 P01 加“有其他可用龙头且全部未封板”。`0 25 19` 是**仍高于 6%**、上限 9.5%、开盘低于 3% 的联动规则。`0 0 0` 是所在底表的原规则。`standard` 取原门，`no_concept` 关闭原概念门，`market` 以等权主板替代分类。另两套底表不含降低突破线的买点 11 至 14，缺号会提示。`0 4 19` 只避弱和替换普通卖点，价格库 112 笔 +143.72%。
- `--local` 的四个参数为突破严格下界、含等号上界、开盘严格上界、卖点编号。前三项填百分数。例如 `5.5 9.5 3 19`。只用标准门、原排序和信号前 1～120 日，`--source theme` 切换主题代理。`--opportunity` 给卖点编号，按原买点和改买点的三种不同入场样本分别统计同笔差值。该机会表只含原 P01 和限涨限开原排序，未另加避弱。
- `--extra` 的三项依次为排序、附加条件、卖点。固定标准门、信号涨幅大于 5.5% 且不超过 9.5%、开盘低于 +3%，取 1–120 日。`0 0 19` 与上一条局部表的主例一致。`0 4 19` 在信号收盘时另避跟随弱，`12 4 19` 还提前强群。三者价格库单仓分别为 99 笔 +813.93%、94 笔 +1,069.85%、96 笔 +1,255.99%。`--rules` 列出两个表对应的买点含义。
- `--signal` 按原序显示当日所有 5.5% 限涨候选，分开给出两套单仓的避弱、名次、是否有空位和拟买。次日开盘只作事后核对。`--source theme` 用主题代理。没有候选的日期不能据此判断线上是否有信号。
- `--find lower-peer-550-19` 是**高于 5.5%** 的单仓事后试验。`lower-peer-550-0` 只换买点，`lower-peer-550-8` 加卖点，`lower-peer-550-39` 去掉普通卖点且不加同伴条件。`linked-peer-3-100-flat-0-0` 是 3 仓。`linked-peer-1-100-open` 是同群涨 1% 替换概念门。相同的规则在不同文件中按本表对应。
- `--case` 只查逐笔证据，第一段 `linked` 代表原行业和概念，`strong` 代表同群涨 1% 替换概念门。第二段 `peer` 或 `theme` 指价格或主题代理，最后是 1 或 3 仓。这八组均用 5.5% 和跟随弱替代。`--day` 查出信号、买入或持有观察日匹配的整笔持仓，未成交股另查订单文件。附加账户另用 `cond-库-排序-附加条件-19-仓数`，例如 `cond-peer-0-4-19-1`。支持 0/4、12/0、12/4，库和仓数与上面相同。卖点 0 恢复原规则的账户用 `--find` 或查订单。原条件另有 `orig-库-排序-4-19`，仅限 0 和 12 两种排序的单仓。
- `recent47` 指 2026-09-23 至 12-04 的连续账户截取，`reset-short` 从其首日收盘空仓开始，两者不是同一笔数。年份键如 `2026` 也是连续截取，`reset-review` 为 2026 年空仓重启。`double` 将单边滑点 0.15% 加至 0.30%，总往返 0.66908%。

## 归档和单位

新版根目录 [verified](../../../artifacts/role_lab_20261213/verified) 和其中的 [interaction](../../../artifacts/role_lab_20261213/verified/interaction) 只用于研究。下列相对路径均从 `verified` 开始。中文表为带 BOM 的 UTF-8，收益、胜率与回撤均为百分数。精确核对请用原始账本，勿用页面已舍入的百分数反推净值。

| 路径 | 用途与单位 |
|---|---|
| `同期同费对照.csv`、`分段与压力.csv` | 157 个账户及每个账户 12 种口径，共 1,884 行。年化按实际日历天数折算，不足 180 天留空。无平仓时胜率留空 |
| `theme_filter.csv`、`pool_*_日期.json`、`waves_*_日期.parquet`、`roles_*_日期.parquet` | 名称过滤、来源与哈希、群组和四角色。每轮一个编号，两个库的编号不通用。日期取 `confirmed`，涨幅为小数 |
| `design.json`、`frozen.json`、`review.json`、`p01/audit.json` | 第 6、7 项设计、选中参数、否决与独立复现。第 6 项开发/筛选原表在 `coarse_train` 和 `detail_*` |
| `diagnostics/metrics.csv`、`diagnostics/axes.csv`、`diagnostics/nearby.parquet` | 独立策略的分段、单维、邻域。第一张百分数，后两张比率用小数 |
| `interaction/selection.json`、`interaction/grid.json`、`interaction/grid_*.parquet` | 补充联动筛选、30 套网格指纹和 571,200 行原始结果。胜率、累计、回撤等为小数。每行分别从各窗口首日重启 |
| `interaction/axes.csv`、`interaction/all_standard.csv`、`interaction/all_no_concept.csv`、`interaction/all_market.csv` | 分项和跨库汇总百分数。`both` 按 1–120 日两库取差的一端，`worst` 取十个口径的差端，不同列不保证来自同一账户 |
| `interaction/accounts.csv`、`interaction/frontier/accounts.csv` | 规则联动和突破下界局部探索，百分数。局部网格 `frontier/local.parquet` 用小数 |
| `interaction/same_entry.csv`、`interaction/frontier/same_entry.csv` | 固定同笔买入，比较退出，收益差为百分点。不将重叠交易当账户 |
| `interaction/allocation/slices.csv`、`interaction/execution/comparison.csv` | 仓数、现金比例和分钟成交压力，百分数 |
| `interaction/replacement/comparison.csv`、`interaction/replacement/reconstructed/grid.csv` | 替换原概念、重建板块规则。比率小数。`followup/slices.csv` 和 `reconstructed/accounts.csv` 为百分数 |
| `interaction/evidence/逐笔依据.csv`、`每日卖点.csv` | 八组单仓与三仓，含确认时间、成员、证据及退出归因。账户间有重复样本 |
| `interaction/resilience/scenarios.csv`、`summary.csv` | 前者百分数，后者随机试验统计用小数。`auction_sides.csv` 逐笔区分未覆盖和异常 |
| `interaction/selection_risk/summary.csv`、`draws.npz`、`checks.json` | 各搜索范围的同步分块重抽、最大值样本和路径核验。`observed_log` 是主例实际对数收益差，`against_probe` 和 `against_peak` 为达到主例与表内极值的次数。`same_buy` 表示保持各自候选和买点只还原卖点重放 |
| `interaction/opportunity/paired.csv`、`same_day.csv`、`events.parquet` | 固定所有次日可买机会的卖点对照、同日选股和证券级证据。收益为百分数，差为百分点。`r19` 等列按卖点编号，`day19` 等为 `checks.json` 交易日序列从零开始的下标，负数代表未结 |
| `interaction/conditioned/peer.parquet`、`theme.parquet`、`cross.csv` | 分库各 14,784 行及同坐标对照，收益等为小数。`selection.csv` 在三类合计 613,872 行上仍以 `0/0/19` 的单仓优势为诊断门槛 |
| `interaction/conditioned/evidence/accounts.csv`、`minutes.csv`、`scenarios.csv`、`nearby.csv` | 附加条件的 24 个账户、延迟、竞价与建库压力、相邻买点。收益等为百分数。`limit.csv` 按委托上限预留份额，收益等为小数 |
| 同目录 `decisions.csv`、`signals.csv`、`trades.csv`、`days.csv` | 前两张是各 511 个候选 × 2 个角色库。`eligible_open` 只指次日可买。`action_0`、`action_12` 是各自单仓在信号日的决定。后两张为 12 个卖点 19 账户的 1,947 笔及 4,898 条持有观察，含重复样本 |
| 同目录 `decision.csv`、`fixed.csv`、`switched.csv`、`changes.csv` | 固定日期、固定各自买入、首选已改变和实际账户独有交易。单笔差用百分点。`increment.csv` 为独立账户净值增量与区间，用小数 |
| 同目录 `gate_placebo.csv`、`permutation.csv`、`dependence.csv`、`search.csv` | 分层打乱入场标记、组内打乱角色、改变角色与退出阈值，收益为百分数。最后一张按每一候选自身对数差统计多次搜索的重抽结果 |
| `interaction/conditioned/direct_filter/`、`direct/` | 避弱与强群优先并避弱的原内核复现。同级 `direct_original/` 另核对原 P01 价格门槛的避弱单仓。`*_checked.json` 为核验结果。原内核 `win` 为毛胜率。比较时应取 `accounts.csv` 的净胜率和按收盘盯市的回撤 |
| `interaction/conditioned/original/accounts.csv` 及其 `evidence/` | 保留 P01 原价格条件，两库各两种排序、避弱与四种退出组合共 16 个账户。`paired.csv` 固定原卖点买入。跟随弱替代的四个账户另有逐笔和每日同行记录 |
| `interaction/conditioned/evidence/switches.csv`、`effects.csv` | 分解不同加入顺序的平均边际差。256 行开关的胜率、收益与回撤为百分数。26 行贡献中，`share` 为对数差占比百分数，`win_points`、`dd_points` 为百分点，`annual` 及其区间为小数，年份列为日对数差之和 |
| 各个账户下的 `orders.csv`、`nav.csv` | 价格原价，`net` 是小数，`nav` 是从 1 起算的净值。`review` 和 `short` 目录对应独立重启。订单可能未买成、未平仓或退市核销 |
| `display/preview.csv`、`display/minute.json` | 盘后展示预览和独立的分钟事件。与日线账户的名单、截止和成本均不同 |
| `outputs.json` | 已完成版本的研究脚本与数据指纹。仓库另存 [reference.json](reference.json) 记录本机清单指纹，不用它重新生成旧结果 |

## 从头重放

以下是实际的生成流程，**会写研究目录**。为保留原始证据，请从独立工作副本开始，其 `artifacts/role_lab_20261213/verified` 应不存在。保留原始目录，勿通过删除检查文件解决校验失败。要求同一版 P01 实现、配置与行情缓存，以及 `artifacts/subjective/roles_20261213/prices.json` 和 `prices.npz`。价格 SHA-256 为 `841fcd18de52259e3734aab0670525980ba7e4c0558ef22c5b26a3b1e1c26490`，P01 参数摘要为 `0c8b2d25e984d2e2`。还要保留行情日线、证券历史、停牌、涨跌停、复权、分钟、竞价、主题、逐日行业、情绪、当时可见成员和 [P01 时点基线](../../../docs/P01_TIMING.md)等本机资料。公开仓库通常不含这些文件。

以下为 PowerShell，模块按顺序执行。生成时建议固定 BLAS 线程，使用与原项目一致的 Python、pandas、NumPy、Numba、PyArrow 和 threadpoolctl。每个阶段失败即停，先检查所需文件和版本。`summary seal` 只用于新副本首次记录，不会覆盖旧清单。留档验证优先使用上方只读命令。

```powershell
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
$env:NUMBA_NUM_THREADS = "10"
function Invoke-RoleExperiment {
    python -m @args
    if ($LASTEXITCODE -ne 0) { throw "Failed $($args[0])" }
}
$r = "research.concept_roles.rotation"
$j = "research.p01.roles"
Invoke-RoleExperiment "$r.pools" --until 20241231
Invoke-RoleExperiment "$r.pools" --until 20251231
Invoke-RoleExperiment "$r.grid" all --threads 6
Invoke-RoleExperiment "$r.coverage" --threads 6
Invoke-RoleExperiment "$r.pools" --until 20261204
Invoke-RoleExperiment "$r.review"
Invoke-RoleExperiment "$r.history" --threads 6
Invoke-RoleExperiment "$r.descriptive"
Invoke-RoleExperiment "$r.diagnostics"
Invoke-RoleExperiment "$r.membership"
Invoke-RoleExperiment "$r.preview"
Invoke-RoleExperiment "research.concept_roles.intraday.core_pool_methods" --input "artifacts/role_lab_20261213/verified/display/waves.json" --out "artifacts/role_lab_20261213/verified/display/core_events.json"
```

继续在同一 PowerShell 会话运行。`capture` 和 `direct` 使用原 P01 回测内核的研究入口，只在进程里适配旧内核，不调用线上日常运行。

```powershell
foreach ($t in @("20241231", "20261204")) {
    foreach ($mode in @("standard", "no_concept", "market")) {
        Invoke-RoleExperiment "$r.p01_tape" $mode --until $t
    }
}
Invoke-RoleExperiment "$r.integration"
foreach ($t in @("20241231", "20261204")) {
    Invoke-RoleExperiment "$j.capture" entries --until $t
    Invoke-RoleExperiment "$j.capture" exits --until $t
}
Invoke-RoleExperiment "$j.integrity"
Invoke-RoleExperiment "$j.study" select
Invoke-RoleExperiment "$j.study" grid
Invoke-RoleExperiment "$j.report"
Invoke-RoleExperiment "$j.frontier" run
Invoke-RoleExperiment "$j.direct" peer --until 20241231
Invoke-RoleExperiment "$j.direct" peer
Invoke-RoleExperiment "$j.direct" peer --low 6
Invoke-RoleExperiment "$j.direct" theme
Invoke-RoleExperiment "$j.frontier" validate
Invoke-RoleExperiment "$j.walk"
Invoke-RoleExperiment "$j.allocation"
Invoke-RoleExperiment "$j.stress"
Invoke-RoleExperiment "$j.uncertainty"
Invoke-RoleExperiment "$j.selection_risk"
Invoke-RoleExperiment "$j.opportunity"
Invoke-RoleExperiment "$j.placebo"
Invoke-RoleExperiment "$j.execution" collect
Invoke-RoleExperiment "$j.execution" evaluate
foreach ($t in @("20241231", "20261204")) {
    Invoke-RoleExperiment "$j.replace_sector" no_concept --until $t
    Invoke-RoleExperiment "$j.replace_sector" market --until $t
}
Invoke-RoleExperiment "$j.replace_sector" compare
foreach ($t in @("20241231", "20261204")) {
    Invoke-RoleExperiment "$j.replace_sector" market --until $t --neutral
}
Invoke-RoleExperiment "$j.reconstruct"
Invoke-RoleExperiment "$j.substitution" collect
Invoke-RoleExperiment "$j.substitution" run
Invoke-RoleExperiment "$j.resilience"
Invoke-RoleExperiment "$j.linkage"
Invoke-RoleExperiment "$j.explain"
Invoke-RoleExperiment "$r.robust" alternatives
Invoke-RoleExperiment "$r.robust" reference
Invoke-RoleExperiment "$r.robust" auction
Invoke-RoleExperiment "$j.scenarios"
Invoke-RoleExperiment "$j.conditioned"
Invoke-RoleExperiment "$j.condition_report"
Invoke-RoleExperiment "$j.condition_increment"
Invoke-RoleExperiment "$j.condition_sensitivity"
Invoke-RoleExperiment "$j.attribution"
Invoke-RoleExperiment "$j.dependence"
Invoke-RoleExperiment "$j.decisions"
Invoke-RoleExperiment "$j.original"
Invoke-RoleExperiment "$j.factor_effects"
Invoke-RoleExperiment "$j.filter_direct" peer --original
Invoke-RoleExperiment "$j.filter_direct" theme --original
Invoke-RoleExperiment "$j.filter_direct" peer --original --until 20241231
foreach ($module in @("$j.condition_direct", "$j.filter_direct")) {
    Invoke-RoleExperiment $module peer --until 20241231
    Invoke-RoleExperiment $module peer
    Invoke-RoleExperiment $module theme
}
Invoke-RoleExperiment "research.concept_roles.intraday.backtest_minute_v7" --out "artifacts/role_lab_20261213/verified/display/minute.json"
Invoke-RoleExperiment "$j.summary" export
Invoke-RoleExperiment "$j.summary" seal
```

本次复算从初次档案复用了与主题剔除无关的 P01 输入、市场行情及价格联动原内核对照。上面列全了对应生成命令。不要把 `--supplement-from` 加到离线分钟回放。`--neutral` 仅为去掉原板块低点约束后重建分类的临时输入，和 `market` 原底表用途不同。

跨机器重放应核对信号、证券顺序、成交日、当日因子、持仓和逐日净值。Parquet 库版本、文件时间戳或文本换行差异可能改变字节指纹。归档比较与从头重算是两种检查，不要改写仓库中的 `reference.json` 来匹配新的清单。

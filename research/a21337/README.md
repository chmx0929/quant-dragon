# A21337 研究目录

当前执行依据见[限价版验证](validation/README.md)、[基准与跨年度结果](../../docs/A21337_VALIDATION.md)。

## 旧同群全池分类和交易寻优

[研究结论及策略规则](../../docs/A21337_PEER_SEARCH.md) · [旧版审查](../../docs/A21337_PEER_VALIDATION.md)

本目录为离线研究。旧 A21337 只作为比较对象。新方案在原风险池内重建股票关系、入场排序和完整卖出路径，不读原概念归属决定新交易。业务概念、业务 ETF、期货只负责研究命名和交叉验证。名称表不向信号模块回流。原研究目录仅用来核验行情、交易时钟、历史风险和账户，不调用归档 P01 交易入口。

## 本机复现

在仓库根目录使用已有的 Anaconda 环境。依赖 `artifacts/p01_business_replacement_20261215` 中的冻结行情和证据、`artifacts/subjective/roles_20261213/prices.npz` 和仓库的本地数据。仅有 Git 文件无法还原全部行情。输出在 `artifacts/a21337_peer_research_v2`。建议保留至少 12 GB 临时空间，关闭其他高内存实验。命令不会调用飞书、券商、调度或外部数据接口。

```powershell
$python = 'E:/anaconda3/python.exe'
$env:NUMBA_NUM_THREADS = '12'
$env:MKL_NUM_THREADS = '7'
$env:OPENBLAS_NUM_THREADS = '6'
function Invoke-PeerResearchStage {
    param([string]$Module, [string[]]$Options = @())
    & $python -B -u -X utf8 -m "research.a21337.$Module" @Options
    if ($LASTEXITCODE -ne 0) { throw "Failed $Module" }
}
Invoke-PeerResearchStage graph
Invoke-PeerResearchStage panel
Invoke-PeerResearchStage rules
Invoke-PeerResearchStage account
Invoke-PeerResearchStage select
Invoke-PeerResearchStage account -Options @('full')
Invoke-PeerResearchStage select -Options @('--post')
Invoke-PeerResearchStage switches
Invoke-PeerResearchStage conditional
Invoke-PeerResearchStage refine
Invoke-PeerResearchStage replay
Invoke-PeerResearchStage names
Invoke-PeerResearchStage verify
Invoke-PeerResearchStage diagnostics
Invoke-PeerResearchStage handoff
& $python -B -X utf8 -m pytest -q tests/test_a21337_peer_search.py tests/test_a21337_peer_labels_audit.py
```

历史实验选择文件已封存。若修改输入和算法，先在 `common.py` 配置独立输出目录，并在 `verify.py` 中为新冻结组合补独立规则核对。不要把新结果混入本次存档。名称模块只读实际历史成分快照或当前行业映射，生成的历史标签统一视为事后解释。

## 数据与阶段

| 文件 | 作用 |
|---|---|
| `graph.py`、`panel.py` | 前一交易日截止的 40/20 日市场残差图、互选、局部三角形、风险、报价、盯市和股票特征 |
| `rules.py`、`space.json` | 4,608 个买点配置、36 个市场门、5 个开盘限制和 244 个退出配置。早期只用前 16 个市场门 |
| `account.py` | 全池事件、持有期锁群、收盘触发、待卖以及单仓资金曲线。大网格的末维按终值、最大回撤、平仓笔数、胜笔数排列 |
| `select.py`、`switches.py` | 分训练期选参、稳定性平滑、分支代表的配对。先生成 frozen，再跑完整区间和事后对照 |
| `conditional.py`、`refine.py` | 三类状态每侧独立筛选，重新按单仓配对，同一组合双侧开盘和退出参数全交叉，跨年时不重置已有持仓 |
| `replay.py`、`verify.py` | 独立逐日重算 A21337 和新方案，逐日检查入场、撤单和退出，抽检 240 个参数组，截断后重建 24 个历史时点 |
| `names.py` | 建立三类名称、留出本人标签检验和未来 20 日相关性对照，禁止回灌候选 |
| `diagnostics.py` | 参数邻域、剔除同群对照、配对时间块重采样、冻结候选投票 |

## 读结果

- 主结果 `results.csv` 中 `net` 是累计收益小数，`win` 和 `dd` 也是小数。各年用当年首日前的收盘净值归一，逐年账户从 2024 年开始。表内 `train/test` 仅为统一的 2024 年底切段，`test` 不能自动视为该行模型的样本外成绩。
- `annual_comparison.csv` 使用中文列名和百分数。`handoff.py` 核验 25 组历史净值、平仓数和胜笔数，导出带 SHA-256 文件清单的 `A21337_peer_search_handoff.zip`。压缩包不包含大网格或原始行情。
- `A21337` 为原版历史。 `pre` 只用 2017–2021 选择，`joint` 结合早期及 2022–2024，`sent` 仅用 2022–2024 情绪门。 `_control` 去掉群条件、群排名和群卖点。 `mix/wide` 为训练截止到 2024 年的两种分支组合。 `post_*` 已观察完整区间。
- `fitYYYY` 和 `tunedYYYY` 使用截至该年末或最近截止日的数据挑选参数，然后在整段回放。 `walk` 和 `tuned_walk` 每年只使用上年末选定的参数。比较应先看 `tuned_walk`，再看 `tuned2026`。
- 组合向量为 `[买点编码, 市场门序号, 开盘限制序号, 卖点序号]`，均从零计。 `tuned_2026.json` 内含完整人读参数。 `tuned2026_ledger.csv` 为中文逐单记录，`orders_expost_labels.csv` 为其余方案带事后名称的明细。 `recent/last_classes.csv` 是 2026-12-04 研究截止日分类，不能当作今日计划。

## 历史同群开盘基准的核对

- 旧开盘假设使用 [tuned2026](tuned2026/) 冻结副本复算，现行策略见[规则](../../docs/A21337_STRATEGY.md)。历史账户、离线选参和生产计划分目录。
- `python -m research.a21337.audit_online` 对照旧版两侧排名、门槛、拟单、开盘假设及每日净值。只验证历史模拟，不能验收新执行引擎。
- `python -m research.a21337.audit_raw` 从归档的逐股原价、状态、预热价格边界和复权因子重建主板面板。历史全市场情绪与风险掩码来自冻结数据。
- `export_seed.py` 用于追溯 2026-12-16 风险与命名起点。它会改写配置目录，日常运行无需执行。实际生产只读已核验底表。

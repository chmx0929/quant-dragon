# 离线复算与证据索引

[主要结果](README.md) · [搜索范围](SEARCH.md) · [历史资料与局限](../../docs/A21337_VALIDATION.md)

研究代码仅使用本地资料。在项目根目录 `E:/quant-dragon` 运行。已使用 Windows 64 位 Anaconda Python 3.13.9、NumPy 2.3.5、pandas 2.3.3、Numba 0.62.1、SciPy 1.16.3。保留上游研究目录、原验证包和本地行情缓存。复算会在项目 `tmp/` 创建独立临时目录，结束时由进程清理。不要加 `-O`，校验依赖断言。

```powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -X utf8 -m research.rotation_v4_20261220 --check-report
& $p -B -X utf8 -m research.rotation_v4_20261220 --threads 8 --phase reference integrity upstream
& $p -B -X utf8 -m research.rotation_v4_20261220 --threads 8 --phase auctionproof boundary footprint overlap cycles gates holding
& $p -B -X utf8 -m research.rotation_v4_20261220 --threads 16
```

- 本次共核对 52 个阶段的 355 张表，合计 910,775 行。29 份分阶段说明记录各轮的试验范围。后续轮次已看过前面结果，记录摘要只便于核对文件内容。
- 第 1 行命令设置解释器。随后一行只核对现有材料，不重选、不解包重建行情。检查 [29 个分阶段说明的固定摘要](inputs.py)、[文件摘要](CHECKSUMS.json)、各目录清单与所有解压表。按日重新计算净值、现金与持仓，按最后平仓日重算胜率，再推导两个估价下 27 个方案的 270 行年度与整段指标。另检查订单的买卖时序、严格穿价、已卖数量与对照结果。最后在内存生成派生报告逐份比对，并核对本目录的本地链接。
- 中间两条按需重建原始面板并复算指定阶段。每个阶段计算后用稳定 CSV 的摘要和行数比对，不覆盖结果。个别后续阶段会读其他阶段已经保留的证据。有效阶段与顺序以 [PHASES](__main__.py) 为准。若验证某段的来历，需要同时验证其依赖或直接跑完整顺序。
- 最后一条是完整复算，包含原始面板重建、多轮组合搜索、拒单、时间重选、季度与多重比较、资金调拨、价格证明和尾部压力。运算量远大于只检查报告。可以按可用逻辑核心数降低线程。不同数值库下若出现浮点或排序差异，应定位首个不一致的表和行。禁止改写原档以使校验通过。
- 本轮不需要 `--export`。新结果只有在指定目录不存在且明确指定阶段时才允许首次保存。不会触碰正式收盘、晨核、飞书、回执、风险起点或以前研究的结果。临时目录中的开发用窄表没有作为交付依赖。

## 计算口径

- [上游首名](../exit_v4_20261220/)和[封存数据](../../tests/release/README.md)沿用历史规则，重建 2017 年起主面板及独立 2011 至 2016 年面板。前者的 2023 年 4 月 10 日以前记录可供市场和候选排序窗口参照。该日账户为空，分支近 12 笔为空。历史账户与注册制后账户不拼接。不能将这些结果导入线上历史。
- [参数](rules.py)和[强度判断](decisions.py)由[双账户内核](engine.py)结算。[明细账](ledger.py)和[独立账户](oracle.py)分别核对逐笔价格、剩余份额、分支状态、净值和订单。反事实从干预之前的状态继续，买卖双方的可用性各自判断。每个情景重新跑整个账户，不直接删掉交易收益。
- 资金从 1 起。净值等于可用及已冻结现金加复权持仓市值。日净值链包含空仓日。年度胜率为该年最终清仓的盈利笔数除以全部已清仓笔数，个股合并收益大于 1e−11 算盈利。两侧同日买同股只计一笔。年度收益为年末净值除以上年末净值减一，年初及年内每个交易日收盘都可以成为当年回撤的前高。整段最大回撤连续计算。日收益样本标准差乘 √242 为年化波动，夏普按零无风险利率计算。事后同波动只作比较，实际可用的留现方法另用当时已知历史。
- 日线严格穿价只是模拟条件。主估价保留早期代理，严格估价另查本地量额与价格并去掉 2025-01-16 前代理开盘的价格改善。严格估价在不同计算阶段有不同内部标识。在 [auctionproof](auctionproof.py) 是 `volume + direct` 且 `reject_titles=False`。在 [credible](credible.py) 中，先屏蔽同样的竞价字段，随后内部 `matched` 也代表严格估价。[两套结果合并](finalists.py)后按 `source` 区分 `main` 与 `strict`。不能只按单一的 `mode` 字段跨阶段合并。

## 读表

| 问题 | 入口 |
|---|---|
| 全部年度和整段 | [两套估价](complete_annual.csv)覆盖 27 个方案。原 [25 项表](paired_annual.csv)不含 2 项叠仓限额。year 为 0 表示全段。w、n 是盈利笔数和已清笔数。win、gain、dd 是胜率、期间累计收益、最大回撤的小数，cumulative 从主段起始计算 |
| 逐晚判断与重放 | [决策漏斗](decision_funnel.csv)保留通过和被挡下的首名。[相反判断](decision_flips.csv)保留对每个符合条件的决策单独改变一次后的影响，按 signal、tag、source 配对。说明见[逐项核对](DECISIONS.md) |
| 每一笔继续持有或卖出 | [续持和分批](HOLDING.md) · [首次资格](holding_choices.csv) · [逐笔重放](holding_changes.csv) · [固定机制对照](results/holding/summary.csv) |
| 原估价交易链 | [年度](annual.csv) · [净值](nav.csv) · [逐笔](trades.csv) · [委托](orders.csv) · [换股](switches.csv)覆盖原 23 个方案。买卖价按表头区分分与元，未成价格记 0。growth 是分摊到该笔的组合对数贡献，ret 是该股合并收益 |
| 严格估价和竞价依据 | [净值](strict_nav.csv) · [逐笔](strict_trades.csv) · [开盘核对](auction_orders.csv) · [不合格依据](auction_gaps.csv) · [首分钟](minute_orders.csv) |
| 寻优、错位和年度复核 | [各组合](all_models.csv) · [不同年代](eras.csv) · [成交压力](pressure.csv) · [七项改动](attribution.csv) · [共同改变参数](fixed.csv) · [缺单后路径](case_trades.csv) |
| 时序、压力和分阶段原始账 | [独立核对](results/reference/witness.csv) · [日截断](results/integrity/) · [个股及市场截断](results/upstream/) · [错过买卖](results/tail/) · [调拨](results/allocation/) · [分钟顺序](results/footprint/) · [快侧持股加预留](results/overlap/) · [按轮中断](results/cycles/) |

[各阶段目录](results/)内的 `manifest.json` 以未压缩的 CSV 记录表名、行数和 SHA-256。超过 260,000 字节的表保存在同目录 `detail.zip`，可直接用 [storage.get](storage.py) 读取。表按 UTF-8 保存，浮点最多 12 位有效数，文本校验统一 LF 换行。例如从项目根目录查看一个严格估价账户在换入日的现金、买款和回款时，可以运行以下命令。

```powershell
& $p -B -X utf8 -c "from research.rotation_v4_20261220 import storage as s; a=s.get('boundary','nav'); print(a[(a.tag=='L35') & (a.source=='strict') & (a.swap_buys>0)][['day','cash','used','release','nav']])"
```

归档可重复、历史时序可核对，仍然不能证明过往每个风险状态、分钟内实际成交顺序、披露可得性或未来收益。详见[可靠性边界](RELIABILITY.md)。

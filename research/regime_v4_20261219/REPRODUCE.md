# 离线复核和文件说明

研究根目录为 `research/regime_v4_20261219/`。使用本机已封存的原件和现行 v4 源码。完整研究结论见[说明](README.md)、[检验](EVIDENCE.md)和[落选方案](SEARCH.md)。历史数据局限见[原发布说明](../../docs/A21337_VALIDATION.md)。复核过程不连接交易系统、远端数据服务或飞书。

## 快速核账

只读归档结果即可运行[快速验算](verify_results.py)。它将 72 组年度复利、逐笔盈亏与折算后的账户资产逐项核对，检查买卖先后、单仓、预算和 1,264 条成交记录。这里的记录横跨多个方案和估价，不能当作独立样本。快速核账不复原原始行情。

```powershell
& E:/anaconda3/python.exe -B -X utf8 -m research.regime_v4_20261219.verify_results
```

## 一条命令从空目录复算

在项目根目录使用 PowerShell 执行以下命令。不要使用 `-O`，核对依赖断言。

```powershell
& E:/anaconda3/python.exe -B -X utf8 -m research.regime_v4_20261219.reproduce
```

[复算入口](reproduce.py)先验证首轮记录和源码，再为本次运行单独创建临时目录。只复制 3 份首轮封存与维护记录。34 个步骤分别启动 Python 进程，从原始资料重建行情、开发网格、选择结果和逐日账户，输出 68 张 CSV。对照现有结果时统一换行符，其他内容逐字比较。复核失败即报错，不用新结果覆盖已保存证据。临时目录在进程正常退出时释放。单个内部研究模块只供开发调试，部分模块会写入本研究目录，不用于日常复核。

本机 Python 3.13.9，NumPy 2.3.5，pandas 2.3.3，Numba 0.62.1，PyArrow 21.0.0。Numba 使用 8 个工作线程，线性代数库限制为单线程。大型数组以只读或写时复制方式映射。需要原始本地数据，包括被 Git 忽略的存档，单独检出仓库不足以完整复算。原外部文件或依赖版本变化时应调查差异，不能直接更新基准。

## 版本和数据

- [开发预案](PLAN.md)与[封存规则](results/locked.json)保存首轮时间边界、参数、每条开发净值摘要和来源指纹。锁定文件按统一换行符计算 SHA-256，为 `d743f333e9e39566c5007fca2071e0b91226e34894633fe4cb260d697a43592c`。锁定后修正统计模块导入及极短历史的空预测，并加入[可逆源码校验说明](results/maintenance.json)。复核时先还原旧源码摘要，再比较候选参数和开发净值哈希。首轮封存原件保留。第二轮与所有后续分析均为事后研究。
- [原始行情装载](panel.py)读取 `artifacts/a21337_validation_20261217/` 中的行情、身份校正、早期补充、风险时间线和竞价证据，执行哈希核对。对主段与早期分别复核预先锁定的 318、145 个首名。市场门通过日可能无合格首名。交易池资格与执行资格分离，风险记录按收盘和晨核各自起点限制新买。早年市场统计存在重建和可得性局限。
- [提取流程](inputs.py)分离收盘候选、交易日索引与执行行情，提取 2017 年起 2,409 个交易日和较早的压力段。另读历史的上证指数序列。独立核验使用本机归档的行情、证券名录、ST、连板与分钟资料。历史原料按只读数据使用，不调用退役程序，不向现行入口注入文件。原始调查、公告可知时间和解禁资料并未全部逐份重建。
- [现行规则](../../online/a21337/model.py)、[正式结算](../../online/a21337/portfolio.py)、[原验证包](../../tests/release/README.md)用于交叉核对。数据流从线上代码到研究单向引用。正式入口不依赖本目录。研究输出不能填补真实历史、晨核回执、模型持仓或实盘成交。

## 复算时重点查看的证据

| 内容 | 程序 | 结果或断言 |
| --- | --- | --- |
| 逐日时序与账户 | [快速回放](engine.py) · [原 v4 一致性](baseline.py) · [正式结算](proof.py) | 原 v4 六个起点与六种原始情景的完整账本一致。[逐账户误差](results/reconciliation.csv) |
| 排名与行情 | [同群](signal_audit.py) · [原价重建](rawcheck.py) | [原价重排名](results/raw_signals.csv) · [简化口径差异](results/signal_check.csv) |
| 首轮锁定 | [试验计数](census.py) · [封存核对](lock.py) | [开发汇总](results/search.csv) · [时间外检查](results/summary.csv) |
| 后续探索 | [状态调整](revisit.py) · [逐年选择](nested.py) · [压力检验](stress.py) | [各起点](results/followup_summary.csv) · [跨年明细](results/followup_yearly.csv) |
| 成交与归因 | [账户归因](attribution.py) · [行情证据](evidence.py) · [期限与阈值](execution.py) | [调价明细](results/minute_bids.csv) · [逐笔](results/fills.csv) · [穿价](results/penetration.csv) |
| 选择偏差 | [邻域](sensitivity.py) · [随机对照](counterfactual.py) · [分块检验](uncertainty.py) | [第二轮多重比较](results/followup_max.csv) · [时间块区间](results/uncertainty.csv) |
| 交易和样本边界 | [截断检验](timing.py) · [跨期连续账](continuity.py) · [纸面公式](shadow.py) | [时钟核查](results/timing.csv) · [跨期结果](results/continuity.csv) · [纸面验证](results/shadow_check.csv) |
| 高板时不变、减半、跳过 | [六组动作](actions.py) | [主结果](results/actions.csv) · [按年](results/actions_yearly.csv) · [窗口和阈值](results/actions_neighbors.csv) |
| 追加反证 | [新股与降温](MECHANISM.md) · [名次迁移](TRANSFER.md) · [空仓时序](CLOCK.md) · [风险分位](RISK.md) | [相对穿价](results/relative_clearance.csv) · [全部漏单组合](results/miss_combinations.csv) · [概率边界](results/miss_probability.csv) |

### 数值约定

- `standard`、`test`、`direct` 分别从 2020-01-01、2024-01-01、2025-01-16 起的首个交易日空仓开始。`carry24`、`carry25` 按 `origin` 表示的更早起点连续运行后再截取统计区间。`early` 限于 2011–2016。名称中的 `test` 只对首轮候选有本轮留出意义。
- `matched` 与 `direct_only` 是估价方式，和上述起点独立。后者仍允许已严格穿过限价的盘中买入，证据不足时不使用开盘价改善。`adverse` 对所有日期均作不利估价。`open_only` 仅用于压力检验。
- `win`、`gain`、`dd` 是小数比例，乘 100 才是百分数。`diff_*` 为相对基准的差额，回撤差小于零代表改善。`logedge` 是相对对数净值贡献。`nav` 是净值倍数，扣除 1 后为收益率。原始订单核对表中的申报价、参考价单位是分，模拟成交表与变化表内的价格单位是元。年度统计按卖出日归属胜负。
- 研究未设置任何定时任务。现有自动流程继续按照[当前交接说明](../../docs/A21337_HARNESS.md)执行。

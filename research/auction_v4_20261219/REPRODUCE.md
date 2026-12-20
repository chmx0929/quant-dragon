# 复算和文件索引

研究开始于上海时间 2026-12-19，补充核验延续到 12 月 20 日。目录名按启动日。截止行情 2026-12-04。基准 [v4](../../docs/A21337_STRATEGY.md)，请同时阅读[数据限制](../../docs/A21337_VALIDATION.md)、[结论](README.md)与[交易时钟](PAPER.md)。本目录不进入正式入口。

## 使用方式

在项目根目录 `E:/quant-dragon` 的 PowerShell 运行。第一行只读现有结果。第二行从原始行情重算主段成交核对表。第三行从空缓存生成和比对主研究，第四行从另一份空缓存核对交叉试验与分钟证据。不要加 `-O` 或关闭断言。单个研究模块的写出入口供最初实验使用，请使用下面的总入口复核，避免覆盖旧证据。

```powershell
& E:/anaconda3/python.exe -B -X utf8 -m research.auction_v4_20261219.checks
& E:/anaconda3/python.exe -B -X utf8 -m research.auction_v4_20261219.evidence
& E:/anaconda3/python.exe -B -X utf8 -m research.auction_v4_20261219.reproduce
& E:/anaconda3/python.exe -B -X utf8 -m research.auction_v4_20261219.combined_check
```

- [快速核对](checks.py)先核对本目录的[文件清单](MANIFEST.sha256)。逐笔复利、现金使用、胜负、跨年重置回撤、严格整分限价、T+1、跌停、分组揭示顺序、缺行情事务回滚、六个启动日期和换股对照都要通过。`committed` 是实付占买前资产的比例，`spent` 是实付金额，二者单位不同。
- [单笔成交证据](evidence.py)只读历史原料和已生成的时间序列，按原来和改动后的两套卖单逐笔重新定价，独立计算两分支预算、20 批揭示时点、振幅、卖出触发日和现金收益。与[主区间中文核对表](trade_review.csv)的 107 行、51 列逐项比较。表内价格单位是元，仓位与收益单位见列名。主估价通过可能包括早期代理。逐笔表的 §leg=0§ 为领涨，§leg=1§ 为突破。对数差为无量纲，先计卖价再计仓位。
- [空目录复算](reproduce.py)重新建立共用输入，依次执行 49 个步骤。175 份 CSV / JSON 文件按名称和内容比较，另 9 份换股、密度和风险文件在内存中规范化后核对。只统一文本换行。临时路径为 `tmp/auction_check_*`，退出时只回收本次临时目录。不会调用正式任务、写出晨核、访问飞书或改写历史原表。
- [追加复算](combined_check.py)重建逐股输入，再用本轮冻结的 D20 观察结果和上一轮市场序列校验 [13 份交叉与分钟表](combined/)。其中 [分钟明细](combined/proof.csv)的 discount 为 −1 时是 v4，为 0 时是原买价组合，为 25 或 50 时是降温压低的基点。slot 为 0 表示买单，2 表示卖单，价格为分，bars 为严格穿过的分钟栏数，−1 表示缺分钟证据。
- 清单使用 UTF-8 解码并统一换行后重新编码，以 SHA-256 记录本目录一级脚本、文档、中文核对表、`results/`、`challenge/` 与 `combined/` 的 CSV / JSON。它可以发现文件变动，不证明当初的选参顺序或样本独立性。开发期已封存的计划摘要另由程序检查。若复算不一致，应先核环境、输入摘要、首次差异文件与记录，不能拿重算输出替代原证据。
- 本机版本为 Python 3.13.9、NumPy 2.3.5、pandas 2.3.3、Numba 0.62.1、SciPy 1.16.3、scikit-learn 1.7.2。使用固定种子、Numba 8 线程、BLAS 单线程。算法库和浮点环境改变可能引起末位差异。

## 输入和隔离

- 原料来自[封存样本](../../artifacts/a21337_validation_20261217/)与[发布验收资料](../../tests/release/README.md)。使用[前一轮面板复建](../regime_v4_20261219/panel.py)、[顺序输入](../regime_v4_20261219/inputs.py)及其依赖。须保留两份研究目录和底层原料。不能把研究缓存带入正式信号、飞书或两条分支的 12 笔记录。
- 主段资料有 2017–2026 的独立账户起点，早期另有 2010 年预热，2011–2016 年只用于压力检验。2026 年到 12 月 4 日。收益、波动、胜率和回撤在 CSV 中为小数，1.0 表示 100%。价格字段依表名使用分或元，逐日委托字段 `bid1`、`ask`、`sold_fen` 为分。`day`、`signal`、`buy`、`sell` 为项目交易日。
- [基线逐日差异](results/alignment.csv)包括 6 个起点乘 7 个估价。主估价 `matched`、直接证据 `direct`、理想开盘 `open`、开盘优价一分压力 `tick`、额外穿价 `miss`、推迟卖出 `late`、不利价 `adverse`。`minute` 从仅直接证据起，`repair` 从主估价起，有分钟资料时尝试用首分钟不利边界替代日线不利边界。

## 关键文件

| 要核对的内容 | 规则与结果 |
| --- | --- |
| 买卖报价、冷启动、仓位和年度 | [纯函数](paper.py) · [逐日核对](paper_check.py) · [两组独立实现](single.py) · [核对结果](results/paper_validation.csv) |
| 收益、回撤、胜率 | [总表](results/single.csv) · [年表](results/single_year.csv) · [净值](results/single_nav.csv) · [逐笔](results/single_trades.csv) |
| 卖单与部分成交证据 | [新报价](reoffer.py) · [实际估价](results/reoffer_orders.csv) · [成交深度](results/single_depth.csv) · [分钟](results/minute_coverage.csv) |
| 定时、切换与额外执行风险 | [每日开关](results/paper_signals.csv) · [分组](results/peer_states.csv) · [额外延卖](results/single_delay.csv) · [故障](results/single_faults.csv) |
| 归因与偏差 | [逐笔](results/single_contributions.csv) · [集中度](results/single_impact.csv) · [参数](results/single_neighbors.csv) · [区块](results/single_blocks.csv) · [多重比较](results/single_multiple.csv) |
| 非首名反证、信号间隔、同风险 | [换股](challenge.py) · [密度](cadence.py) · [配平](weight.py) · [附加结果](challenge/) |
| 首轮开发与后期反证 | [完整研究脉络](RESEARCH.md) · [初选证据](results/decisions.json) · [验证](verify.py) · [独立成交](tranches.py) |

总表中 `tag` 的 `v4` 为原规则，`R25` 为仅卖价，`D20half` 为仅调仓，`hybrid` 为合用，`reserve` 为合用再留 5% 预算，`steady` 为 R25 配合全时段半幅，`fresh` 为独立起点开始新建 D20 观察组。`tag=strict` 和 `tag=direct` 改的是观察组的证据口径。`mode=direct` 改的是账户成交证据。两者不要混淆。

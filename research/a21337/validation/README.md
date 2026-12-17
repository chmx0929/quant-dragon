# A21337 限价版复核与复现

适用于 2026-12-17 发布的 `a21337_limit_v3`，参数指纹 `81cfd6ee071b992a`。此目录只做研究和复核。线上入口、任务说明和账户归档在[生产验收](../../../docs/A21337_PRODUCTION.md)中。研究脚本不能提交订单、签发晨核、回填计划或切换定时任务。

[结论与限制](../../../docs/A21337_VALIDATION.md) · [逐日回放](../../../docs/A21337_REVIEW.html) · [当期配置](../../../config/a21337.py) · [当前规则](../../../docs/A21337_STRATEGY.md) · [旧同群对照](../tuned2026/)

## 离线归档

[打包代码](bundle.py)只接纳证据清单中的指定代码及复核文件。本机使用 `python -B -S -m research.a21337.validation.bundle` 生成 `artifacts/a21337_validation_20261217/A21337_limit_v3_review_20261217.zip`。加 `--check` 时只比对当前内容和已有压缩包。两者都会在系统临时目录校验所有字节，移除 Python 搜索路径与第三方库后运行下列前两条命令。压缩包只适合本人留档。它保留必要的源码、工作簿标识、业务映射和风险起点，排除访问凭据、实时记录、原始行情与训练权重，不可用于部署或公开分发。

## 先用随仓库提供的材料核对

以下命令从项目根目录运行。使用 Python 3.11 或更新的兼容版本，本机解释器为 `E:/anaconda3/python.exe`。前两条只用标准库，无需行情、密钥或本机生成的大文件。

```powershell
$python = 'E:/anaconda3/python.exe'
& $python -B -S -m research.a21337.validation.verify_records
& $python -B -S -m research.a21337.validation.tables --check
& $python -B -m pytest tests/test_a21337_publication.py
```

- [verify_records.py](verify_records.py)先检查[清单](records/manifest.json)中列出的执行代码、历史冻结文件、回放和统计文件，再从页面内嵌的每日净值和委托复算每个窗口及年度的收益、胜率、最大回撤。逐笔检查信号在前、T+1、整分报价、未成交、仓位与复利。6 个重叠区间、2 种估价合计 12 条路径，共 1,008 行拟买，950 行平仓。这里有重复的起点和相同交易，不能当成 950 个独立样本。另按每个窗口核对重建委托的日期、方向、代码、分支和限价摘要。按日期、证券和方向去重有 435 笔，包括 222 笔拟买和 213 笔待卖。
- [tables.py](tables.py)只读小文件，核对研究报告中带标记的表格。只有审核过数据源和口径后才用 `--write` 刷新表格。文字说明另行维护。个人机器上的摘要能检测意外改动，不能替代外部签名、独立时间戳和当年真实收到数据的证明。
- [决策记录](records/decisions.json)区分挑战模型、仓位方案和正式参数。[开发预案](PROTOCOL.md)对应的唯一候选 1408 在复核期超过回撤上限。冻结摘要为 `29437c37d17c6a055139437bf51853e9c48bebafc9d08e9e966f2be2170d45da`。[仓位预案](CAPITAL.md)保留 `fixed_5000`，文件摘要为 `4dc2e6207754a7cb8d46a9a403e433789188fb7b7fa8e2ddc0c1b1e1f9629984`。摘要分别在 [lock.py](lock.py)、[sizing.py](sizing.py) 中复核。不得用重新封存当作通过原检验。`engine/a21337_peer.py` 冻结时使用 CRLF 换行，[Git 属性](../../../.gitattributes)只对此文件保留原字节，避免在入库或检出时改变指纹。
- 如源代码或数据发生非预期变化，先查差异。修改当前配置以后的新研究须另留版本与原结果，避免把后来的试验冒充当时已锁定的决定。

## 只读数据字典

所有收益、回撤、胜率使用小数。最大回撤为正的跌幅。CSV 使用 UTF-8 签名和 LF 换行。页面委托中的整数价格使用分，页面展示为元。`window` 是名义观察起点，`begin` 为首个开市日。每个起点空仓重新开始，不能跨起点拼接。

| 文件 | 阅读方法 |
|---|---|
| [annual.csv](records/annual.csv) | `matched` 使用核验后开盘代理及直接竞价，`direct_only` 仅承认直接竞价。`original_tuned2026` 是旧开盘筛单的纸面模拟，`challenger_1408` 是未采用的模型。胜场 `w`，平仓 `n`，累计 `gain`，最大收盘回撤 `dd`。 |
| [assumptions.csv](records/assumptions.csv) | 按完整账户重跑仓位、报价、触价、延卖等情景。`open_cancel` 仅作开盘筛单对照，不能用它下单。 |
| [reconciliation.json](records/reconciliation.json) | 各区间的账户复算、生产路径对照、分钟覆盖和区块重抽。分笔交易见回放中相应起点。 |
| [cross_checks.json](records/cross_checks.json) | 截断时钟、同群扰动、价格上下界、直接和历史竞价、独立逐股数据及十进制账簿复核。`clocks` 还包含交接日与连续账户两项离线演练。 |
| [order_sources.json](records/order_sources.json) | 逐份公告原件链接、摘要和覆盖。身份、案号、解禁及空窗口的判断见[委托复核](ORDER_EVIDENCE.md)。 |
| [benchmark.csv](records/benchmark.csv) | 沪深 300 全收益指数，分别使用满额和初始半额，其余现金不计利息。 |
| [components.csv](records/components.csv) · [stability.json](records/stability.json) | 逐项去掉同群或市场条件、漏买、邻近参数及跨年稳定性。区块重抽不能消除反复选参的偏差。 |
| [pool_draws.csv](records/pool_draws.csv) · [pool_ranks.csv](records/pool_ranks.csv) | 同日入围池内随机抽取及固定分位，见[对照设计](CONTROL_DESIGN.md)。每组 4,096 条随机路径。`dd_at_least` 计算回撤不高于固定首名的比例。 |
| [missed_mornings.csv](records/missed_mornings.csv) | [买卖晨核同时中断](MISSED_MORNINGS.md)的完整枚举和随机统计。`worst_date` 是最低收益对应的中断首日，`peak_date` 是最大回撤对应的中断首日。 |
| [multiple_tests.csv](records/multiple_tests.csv) | 2,001 组邻近参数的同步区块重抽，见[选参影响检查](MULTIPLE_TESTS.md)。分母为各行的 `replicates`，只诊断选择效应。 |
| [lockdown.json](records/lockdown.json) | 构造封死跌停、首次开板和延卖压力，仅用于说明交易风险。 |

## 有本机大文件时的复核

本机对本轮生成的 45 个超过 10 MiB 的 NumPy 数组做了 NTFS 透明压缩，原路径不变，压缩前后的字节摘要记录在 `artifacts/a21337_validation_20261217/storage_review.ndjson`。没有改动数据格式，正常读取即可。

全量行情、原始公告、分钟线、模型、临时缓存和探索结果在 `artifacts/a21337_validation_20261217/` 及项目既有行情目录。正式复核以 `confirmed/` 为准。`confirmed/release_results/` 存放修正开盘验证后的结果，早期压力段在其 `earlier/` 子目录。每个账户保留 `daily.csv`、`orders.csv`、`report.json`、`production.json`、`cash_proof.csv`、`cash_proof.json` 和分钟检查。原始数据体积大且有供应商授权要求，不随小文件分发。缺缓存时只能核对已附的统计、代码与逐日记录。

```powershell
$python = 'E:/anaconda3/python.exe'
& $python -B -m research.a21337.validation.lock
& $python -B -m research.a21337.validation.dashboard --check
& $python -B -m research.a21337.validation.publication --check
& $python -B -m research.a21337.validation.handoff_drill
```

`publication --check` 从本机复核产物、两次锁定记录和代码重新生成内存中的发布内容，按字节与现存小文件比较。`dashboard --check` 比较已对账的账户与 HTML。`handoff_drill` 在临时目录演练本地切换，写表接口由内存假件代替。以上命令不提交外部发布。

### 需要重新生成衍生产物时

以下是计算顺序，不是自动更新流程。多数模块不加参数也会覆盖同名**研究**产物。先在隔离副本中保留原始参考件、配置、既有研究输入及两份锁定记录，再按说明核查参数。运行格式为 `python -B -m research.a21337.validation.模块名`。不要加 Python 优化选项，校验会用到断言。

1. 早段补价在 `anchor_history` 核对历史基准之后由 `extended_panel` 重建，`extended_panel --compare` 比较补价前后所有拟买记录和逐日净值。已生成的补价文件位于 `confirmed/extended_before_2010/`。对 `settled`、`cash_proof`、`settled --minute`、`components`、`settled --robustness` 依次各运行一次默认段和一次追加 `--older` 的早期段。`price_audit`、`pool_control`、`multiple_tests`、`missed_mornings`、`benchmark`、`lockdown`、`stock_path`、`issuer_windows` 处理对应对照或核对。`stock_path` 会用同一供应商按证券重新取得的缓存，在 40 位十进制精度下重算现金、持仓和盯市。运行 [trade_audit](trade_audit.py) 核对成交证据计数，并生成 `opening_counts.csv`。`settled` 对每条发布路径保留原交易，按明确布尔类型重算成交计数，日后重跑也走同一处理。旧冻结模块 `evidence.trading` 的 `missing_opening_exit` 和 `full_day_after_open_sales` 可能对含空值的对象列按位取反，历史探索摘要的这两项作废。以发布版 `cross_checks.json` 的 `opening_counts` 为准。旧文件中的 `entry_at_open` 和 `exit_at_open` 仅表示估算价格与开盘价相同。接着运行 [morning_clock](morning_clock.py)，仅保留前一日计划、触发和当时可用字段，先封存重建报价，再与研究账比较。研究输出在 `confirmed/release_results/preopen_quotes.csv`，各起点的独立摘要随 `cross_checks.json` 保存。
2. `horizon` 单独启用 Numba 下标检查，使用单独的编译缓存。`horizon --formation` 检验同群历史。`rank_roundtrip` 逐日从截断行情重建 2022 年起的排名。`anchor_history` 核对更早的长期停牌基准。`historical_clock` 在增加 `--earlier` 时检查 2011–2016，默认检查 2017–2021。两段各自追加 `--extend` 可以将补价后的截断输入与旧历史矩阵比较。最后使用 `historical_clock --earlier --extend --corrected` 将 2011–2016 的截断重建与补齐停牌前价后的完整矩阵核对。早年较小的市场规模和缺乏停牌标识的无报价日单列，不能据此降低生产完整性要求。
3. 在 `morning_clock` 与 `settled` 结果就绪后，运行 `handoff_drill` 验证旧空仓与预热行情交接，运行 [book_drill](book_drill.py) 连续检查 456 日模型账。加 `--limit 36` 只测前 36 日，不生成完整复核摘要。演练禁止网络，只在系统临时目录用虚构工作日作为文件键。保留观察顺序，原始交易日另作比较。收盘使用已核对的历史特征和剔除掩码，盘前使用按证券取回的独立报价与状态。跳过实际业务命名和接口到达时间，用内存表代替飞书。两次运行都不改正式档。连续演练的摘要位于 `confirmed/book_drill.json`。
4. 核对通过后依次运行 `dashboard`、`publication`、`tables --write`，再执行本页的只读检查。仅文档改动不需要重跑模型。调整成交或排名逻辑应先重算受影响的全部账户并重新报告差异。

```powershell
# 单独的 PowerShell 进程中运行，结束后退出该进程
$env:NUMBA_BOUNDSCHECK = '1'
$env:NUMBA_CACHE_DIR = Join-Path $env:TEMP 'quant_dragon_bounds_20261217'
E:/anaconda3/python.exe -B -m research.a21337.validation.horizon
```

## 研究链路索引

| 环节 | 主要模块和证据 |
|---|---|
| 时间与原始资料 | `data`、`references`、`continuity`、`auction`、`bridge_2017`、`distant_source`、`distant_panel`、`distant_risk`、`distant_test`。2010 年预热，2011–2016 压力，2017 年起为另一个数据段。 |
| 同群与特征 | `observations`、`factors`、`funds`、`flow`、`rules`、`learn`、`neural`、`pack`。估值、分档资金流和学习器仅在研究端使用。 |
| 搜索与淘汰 | `campaign`、`split`、`stagger`、`focus`、`offers`、`routing`、`shortlist`、`scrutiny`、`neighborhood`、`choice`、`lock`、`controls`。`stage`、`release` 属历史挑战模型试验，未接入正式入口。 |
| 身份与精度 | [换码约定](IDENTITY.md)、`identity`、`alias_feed`、`aligned`、`aligned_signal`、`market_identity`、`market_recent`、`older_parity`、`exact_inputs`、`independent`、`precision`。旧代码更名后按当日身份归一，避免把同一证券算两遍。 |
| 公告与解禁 | [风险时点](HISTORICAL_RISK.md)、[核验依据](EVIDENCE_RULES.md)、[披露审计](DISCLOSURE_AUDIT.md)、[解禁审计](UNLOCK_AUDIT.md)、[其他主体](OTHER_ISSUERS.md)。`source_union`、`vintage_review`、`notice_index`、`order_sources`、`issuer_check`、`review_public`、`document_check`、`float_recheck`、`pages_audit`。 |
| 估价与账户 | [执行复查](EXECUTION_REVIEW.md)、[早期诊断](DIAGNOSTICS.md)、`baseline`、`execution`、`ladder`、`sizing`、`verified_orders`、`print_source`、`settled`、`decision_path`、`cash_proof`、`minutes`、`minute_bound`、`fill_audit`、`stock_path`。早期探索数字可能与最终估价不同。 |
| 归因与发布 | `transfer`、`resilience`、`components`、`pool_control`、`multiple_tests`、`missed_mornings`、`dashboard`、`publication`、`tables`、`verify_records`。历史同群规则和仓位选择各自锁定，不允许由诊断报告回写线上参数。 |

原始接口的 `--fetch` 选项会发起行情或公告请求，受授权、额度、日期覆盖和事后修订影响。直接源和明细缓存由数据保管者留存。独立复取不能重建当时的最早到达时刻。复用历史数据继续找冠军也不能制造新的样本外证据。

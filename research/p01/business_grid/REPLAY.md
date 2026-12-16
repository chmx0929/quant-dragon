# 回放、寻参与复核

## 查看暂停时的零费用结果

直接打开[阶段看板](../../../artifacts/p01_business_replacement_20261215/stage/index.html)。已有汇总、拟单与每日净值的哈希见[清单](../../../artifacts/p01_business_replacement_20261215/stage/manifest.json)。[阶段结论](RESULTS.md)和[断点](PAUSED.md)各自保留主段截止日和任务暂停时点。

仅需从现有账本重新生成看板和三张 CSV 时，可在根目录运行以下命令。它只覆盖研究目录下的阶段导出，核对 T+1、成交数、终值与回撤，不抓取行情、不重跑策略、不恢复暂停任务。源账本缺失时应先核对本机产物目录。

```powershell
E:/anaconda3/python.exe -m research.p01.business_grid.stage_report
```

## 原含费试验的回放与参数

所有命令在项目根目录执行。建议先查[主报告](README.md)和[事前约定](PROTOCOL.md)。本目录只处理已封存的历史交易日。研究输出均在 [artifacts/p01_business_replacement_20261215](../../../artifacts/p01_business_replacement_20261215/)，不触发调度、推送或账户操作。下文的路径省略此前缀。

## 查任意参数，不重跑整张表

以下命令复算线上原参数的财报替换。个股、买方、卖方均从 0 编号。原配置固定为 364 / 96532 / 975。将模式改成 `online` 即原行业与原概念，`joint` 为公司文本，`joint_fin` 为财报，`joint_fin_peer` 另要求同伴有合格财报。一次复算同时生成逐日账户、逐笔订单、分段表现、L1 停开和业务凭据，输出到 `lookup/`。

```powershell
E:/anaconda3/python.exe -m research.p01.business_grid.replay joint_fin 364 96532 975
E:/anaconda3/python.exe -m research.p01.business_grid.replay online 364 96532 975
E:/anaconda3/python.exe -m research.p01.business_grid.internal_query joint_fin 96532 975
E:/anaconda3/python.exe -m research.p01.business_grid.extra_replay historical joint_fin 29985 7701
E:/anaconda3/python.exe -m research.p01.business_grid.extra_replay technical joint_fin 5362 975
E:/anaconda3/python.exe -m research.p01.business_grid.extra_replay integrated joint_fused 96532 975
E:/anaconda3/python.exe -m research.p01.business_grid.proof_axes --read largest10 top10 p1 replace --buy 96532 --sell 975
```

- `cross_best.csv` 含不同目标对应的全网格参数。分组最优查 `by_strategy/<模式>/families.parquet`，以 `legacy, pool, gate, sell, choice` 为键。每组含三个参数编号、单仓绩效、原始策略参数及命中数量。`rules.csv` 汇总所有候选池，`stocks.csv` 按个股条件汇总。统计某类组合的总数时只取同一种选择标准，通常用 `full`。其他标准可能没有符合条件的组合。
- `strategy_buy.parquet` 及 `strategy_sell.csv` 的行号分别是买方编号和卖方编号。将买方最后八列换成 `design.STOCK_AXES` 中第 `stock_id` 个笛卡尔积。排序遵循 Python `itertools.product` 从右侧最后一维先走。开盘涨幅 0 表示必须低于参考昨收。原始 31 买点会自行决定价格门，表中跨用的统一门只作占位。固定卖点 20、21、22 自带持有期，不受回撤等占位列影响。
- `grids/<网格>_<联动库>_<模式>/` 中 `maps.npz` 的 `buys` 与 `sells` 将每个名义参数映射到其代表行号。用这两个值筛选同目录 `results.parquet`。保留等价路径的第一组坐标，若要统计名义命中数需乘上两侧重数。这一步不适用于另有专属编号的 `stock` 与 `internal` 之间的互查。
- `internal/buy.parquet` 与 `internal/sell.parquet` 记录内置阈值扩展网格的独立编号。前缀完整保留原 112,616 × 3,250 表。每个模式的 `maps.npz`、`scan.npz`、`families.parquet`、`winners.csv` 与各目标的逐日、逐笔复核分别存放。特别注意 `protect` 在扩展表中是保护模式编号，对应 [interior.py](interior.py) 的 `PROTECTION`。原表只使用其前两档。
- `historical_exits/buy.parquet`、`historical_exits/sell.csv` 为旧日线卖点专项。上面的旧卖点例子是一个事后最高收益、长期不止损的极端情形。`volume10` 除 10 得成交额倍数，`drop10` 除 10 得分类下跌百分数。`protection` 为 −2 关闭、−1 保留原情绪保护，非负数表示仅在浮盈严格超过相应百分数时保护。大盘破线、硬止损优先于保护。
- `technical/forms.csv` 保存 18 类形态的全部参数，`technical/entries.csv` 保存附加门。`buy_id = form_id × 6160 + entry_id`，卖方沿用原编号。`technical/equality.csv` 为原形态与基础买卖表的重叠检查，`sampling.csv` 为从单股历史日线独立重算的形态数。各专项的 `extra_transfer/<专项>/transfer.csv` 可查同一买卖参数换分类、停开、跨期和单独起算。
- `proof_axes/fixed.csv` 按四个字段筛选。占比用 `s05 s10 s20 s30 s50 largest10`，收入领先用 `top10 top1 deep none`，同伴用 `p1 p2 p4 both`，概念量价用 `replace strict bull fast slow`。各枚举值详见[试验方案](PROTOCOL.md)。`mapping.csv` 对应实际计算目录，`winners.csv` 只记录有达标坐标的目标。
- `equity`、`train`、`screen` 均为期末资产倍数，依次截至 2026-12-04、2024-12-31、2025-12-31。减 1 后为净收益率。`dd` 为回撤正数，`n` 为已平仓笔数，`w` 为净盈利笔数。`n_train` 与 `n25` 分别是前段及 2025 单年按退出日统计的笔数。`r25`、`r26`、`later` 为收益率。平均数或开放仓不能代替成交净胜率。

## 数据边界

1. [verify_online](../verify_online.py) 从项目的收盘市场上下文和角色价格库复算 96 笔参考。参考文件有较早版本延后处理的弱群候选，本次核对剔除条件、锁定波段与标志，再按当前顺序重建排名。新增可解释的一条价格精度边界候选保留，逐笔及账户需完全对齐。不能通过更改原交易或手调净值来对齐。
2. [capture](capture.py) 从主板取宽表，不能从线上最终入选股反推。含日历、涨跌停原价、停牌、因子、当日可得市值、尾盘原始分钟线、行业与旧概念旁路。股票池、指数、价格和营业分项输入来自本项目。原 346 项以 `distillation/analysis/business_elastic_250/business_position_tickets.json` 中的 `ok` 状态为准，配合 2026-12-02 分类快照。指数按代码核对 `data/ths/ths_index.pkl`、`idx_daily.pkl` 和 `ths_daily_full.pkl`。文本使用 2026-12-15 企业快照。
3. 按 [主营业务构成](https://tushare.pro/document/2?doc_id=81) 分产品及行业获取分项。另取合并利润表和[实际披露日期](https://tushare.pro/document/2?doc_id=162)。保留正的人民币收入，使用同期营收并过滤占比超过 101% 的分项。最早可用日期有相互冲突营收时不采用该公司当期数据。`filings/` 保存原始快照及哈希。`financial_evidence.parquet`、`financial_ranks.parquet` 保留科目及信号日名次。
4. [同花顺成分](https://tushare.pro/document/2?doc_id=261) 的进出日期无法支持本区间逐日还原。不能据上榜日期、指数上市日或财报日期推定成员加入日。仅用可验证的原始快照会出现空集，不能当作收益为零的交易策略。
5. [开盘竞价数据](https://tushare.pro/document/2?doc_id=369) 覆盖后 456 日。全期容量另以 [09:30 成交量](https://tushare.pro/document/2?doc_id=353) 的四分之一代理较早阶段。两段分别计算，不混用解释。默认模拟没有撮合顺位，不能据此保证实际成交。
6. 原始输入与研究结果在本机，自动化任务不会读取该目录。若分类快照、市场面板、同群逻辑、财报或原参数变更，应隔离旧输出后完整复算。不要将历史目录换名后当作当前结果。分块校验失败时保留现场，排查输入与实现差异，不跳过校验。
7. 对实际拟单和基础价格库中仅因收入排名合格的记录，另用[上市公司全量公告](https://tushare.pro/document/2?doc_id=176)按公司代码及实际披露日定位年报、半年报原件。下载来源限巨潮资讯正式公告。索引保留链接、哈希、单位和 PDF 页码，同页文字匹配与人工看图核对分开标注。分项和合并营业收入的原始证据可用电子表格打开 `issuers/filings.csv` 查看，同日排名明细查 `issuers/peers.csv`。可比范围是原业务池成员中已经披露的公司。

## 复算顺序

使用项目 Python 及 requirements 中的 NumPy、Pandas、Numba、PyArrow、Tushare，另需 `threadpoolctl`。需要补采时，复用项目配置的只读数据接口。先确认本机快照和输入文件仍为本次版本。以下按逻辑顺序列出，实测可在不同进程并行执行彼此独立的组。全量明细会使用大量本地磁盘，常规复核只需上面的单坐标回放。

```powershell
$env:PYTHONUTF8 = "1"
$env:NUMBA_NUM_THREADS = "8"
$env:OPENBLAS_NUM_THREADS = "1"
$env:MKL_NUM_THREADS = "1"
function Invoke-BusinessStudy([string]$Module) {
    E:/anaconda3/python.exe -u -m "research.p01.business_grid.$Module" @args
    if ($LASTEXITCODE -ne 0) { throw "研究失败 $Module" }
}
Invoke-BusinessStudy capture
Invoke-BusinessStudy design
Invoke-BusinessStudy themes
Invoke-BusinessStudy peers
Invoke-BusinessStudy relevance
Invoke-BusinessStudy disclosures
Invoke-BusinessStudy receipts
Invoke-BusinessStudy fin_universe
Invoke-BusinessStudy audit
Invoke-BusinessStudy financial_search fixed
Invoke-BusinessStudy evidence_audit
Invoke-BusinessStudy attribution
Invoke-BusinessStudy minutes
Invoke-BusinessStudy stress
Invoke-BusinessStudy auction_data
Invoke-BusinessStudy capacity
Invoke-BusinessStudy inside
Invoke-BusinessStudy halt
Invoke-BusinessStudy integrated fixed
Invoke-BusinessStudy integrated cpu
Invoke-BusinessStudy recent
Invoke-BusinessStudy proof_axes
Invoke-BusinessStudy technical_universe
Invoke-BusinessStudy technical_forms
Invoke-BusinessStudy technical_check
Invoke-BusinessStudy search --resume
Invoke-BusinessStudy financial_search cpu
Invoke-BusinessStudy financial_search collect
Invoke-BusinessStudy extensions cpu
Invoke-BusinessStudy proof_search
Invoke-BusinessStudy role_axes
Invoke-BusinessStudy role_study
Invoke-BusinessStudy grid_check main
Invoke-BusinessStudy grid_check extra
Invoke-BusinessStudy internal_search --modes joint_fin online joint
Invoke-BusinessStudy extra_transfer internal
Invoke-BusinessStudy historical_search
Invoke-BusinessStudy extra_transfer historical
Invoke-BusinessStudy technical_search
Invoke-BusinessStudy extra_transfer technical
Invoke-BusinessStudy risk_view fixed
Invoke-BusinessStudy risk_view grid
Invoke-BusinessStudy risk_view search
Invoke-BusinessStudy walk --scenarios standard announced prior
Invoke-BusinessStudy carry grid
```

大规模网格采用 Windows NVIDIA 显卡、驱动和 NVRTC，使用双精度。NVRTC 可单独安装到本地研究输出。当前内核固定参考收益和回撤，换参考必须同时更新阈值并通过对照检验。GPU 的 `part_*.npz` 每 50 个个股组合原子写入，保存窗口与实际计算输入的版本核对。不会写出几万亿行交易历史，保留每类的五个最优坐标、计数、映射和按坐标复算的代码。

```powershell
E:/anaconda3/python.exe -m pip install --target artifacts/p01_business_replacement_20261215/runtime nvidia-cuda-nvrtc-cu12==12.9.86
Invoke-BusinessStudy by_strategy --modes joint_fin online joint --limit 3
Invoke-BusinessStudy pairwise
Invoke-BusinessStudy champions grid
Invoke-BusinessStudy stability grid
Invoke-BusinessStudy report grid
Invoke-BusinessStudy by_strategy --modes joint_fin online joint
Invoke-BusinessStudy summarize
Invoke-BusinessStudy summarize --collect
Invoke-BusinessStudy champions cross
Invoke-BusinessStudy stability cross
Invoke-BusinessStudy risk_view cross
Invoke-BusinessStudy risk_together
Invoke-BusinessStudy risk_cross evaluate
Invoke-BusinessStudy risk_cross evaluate --scenario prior
Invoke-BusinessStudy paired_cross
Invoke-BusinessStudy carry cross
Invoke-BusinessStudy integrated gpu
Invoke-BusinessStudy report cross
```

补充的原件复核用独立的 `pypdf`。首次取报告时需要公告权限和网络，已有逐份索引时加 `--offline`。临时 PDF 放在输出目录内的 `tmp/pdfs`，不分发原始文件。扫描图表按原件页码和表头复查。报告索引不参与候选、排序、调参或回报计算。

```powershell
E:/anaconda3/python.exe -m pip install --target artifacts/p01_business_replacement_20261215/reader pypdf==7.4.0
Invoke-BusinessStudy issuers
```

附加模式若再展开八项个股条件，使用 `Invoke-BusinessStudy extensions gpu --modes 模式名`，先有同名默认坐标对照。想在 `cross_totals.csv` 和 `cross_best.csv` 同时列入这些组，须给 `summarize --collect --modes` 指定全部模式。前段与均衡选参都按预设日期截断，分段净值承接旧仓。专项 `walk` 才每年从空仓开始。原表与各专项有重叠，不能累加成独立样本量。

本地浏览器检查需 Playwright 与 Chrome。运行 `Invoke-BusinessStudy check_view grid` 与 `Invoke-BusinessStudy check_view cross`，会检查明暗主题、桌面和手机宽度、筛选切换、回放与链接。单元测试运行 `E:/anaconda3/python.exe -m pytest`。

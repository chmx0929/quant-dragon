# Quant-Dragon 项目入口

2026-12-20 上海时间。当前本机正式模型 **`a21337_gh45`**，参数指纹 **`75dd355ac6ba1a83`**。在 18 日原件上已完成一次性首跑，真实创建时间 **2026-12-20T22:46:33+08:00**。21 日起按 GH45 运行。用户维护 DeepSeek Harness 定时任务。系统只生成计划、晨核和模拟账，不连接券商。

## 运行边界

- [命令](scripts/a21337.py)与 `python -m online` 共用 [CLI](online/a21337/cli.py)，无参数只读。[GH45 参数](config/a21337_gh45.py)和[实现](online/a21337/gh45/)为现行入口。`config/a21337.py` 固定 v4 历史参数和共用截面，其历史状态不能用来决定现行版本。开发验收只执行下方离线检查，不启动正式任务或远端补表。
- 唯一承接链位于 `data/live/a21337/`。16 日 v1 原计划 → 17 日 v3 原晨核 → 17 日 v4 首跑计划 → 18 日 v4 晨核与计划 → `gh45/plan_20261218.json`（`f0a294d83fb82310…`）→ 21 日起的 `gh45/` 档案。17 日 v3 原计划保留作旁证。禁止重跑首日、回填晨核、跨缺口、改写旧摘要或从研究及飞书反建凭据。
- 18 日 GH45 首跑基于当日快照及截至当日的市场预热，领涨市场门未过，双侧空仓，无买单、无待卖。快慢现金各半，四组已平仓记录和正式首名成交额历史从空开始。没有导入回测交易或预建 21 日晨核。退市整理期补充证据 `gh45/seed/eligibility.json`（`41405a2a33322487…`）独立锁定，21 日起按交易日修正资格。18 日原件不变，复核后空仓结论一致。
- 沪深主板原池和风险约束不变。同群只看至 T−1，323 个业务概念及业务 ETF、期货分别命名。领涨取原情绪或成熟情绪通过的首名再核前五日均价动量 ≥5%，不递补。领涨开仓须过成熟情绪，突破按量价门。两侧新买均过 K 风险检查。合格首名每天记录，可影响慢侧退出。
- 两侧各限一仓。全空且有新单才重新分本金。T 之前 20 日无首名或 M1 为负时快侧 95%，否则 5%，慢侧取余。按侧与分支维护最近 12 笔完全平仓复权收益，满窗负复利预算基准 25%，其他 50%，另按波幅、成交额和高板调整。历史、现金或持仓异常须停核，不得自动清零。
- 只用当日官方参考价。领涨两侧折让 60 基点，突破快慢各折让 40、50 基点。整分严格低于折后价，按限价锁量，禁止预支同日卖款。快侧 G/H 续持，慢侧领涨 80% 和 20% 分批，突破回落 2% 优先。T+1，严格穿价，停牌、封死跌停和未穿价延卖。每份独立到期，不能重置或撤回。真实委托或部分成交与模型不符时先人工核对。
- 可申报晨核须在 09:23 前完成本地封存、飞书写入回读和 `dispatch` 确认。未确认时取消新增、原待卖延续。只向[专用 GH45 工作簿](https://my.feishu.cn/sheets/KSo6s49NphYpxAtNn1ScT0whncc)按年追加限价晨核、计划和持仓；该新簿 2026-12-20 新建，仅含 GH45 四类年度页，旧 A21337 工作簿全页备份后已删除（备份 `artifacts/gh45_newworkbook_20261220/`）。行键带 `_gh45` 后缀。限价漏斗仅保留最新基准日，七列十二层，见[首跑明细](docs/GH45_FUNNEL_20261218.csv)。补表单独授权，仅同步已封存原件，不生成回执。
- 保留原始行情、公告、风险起点、全部封存档案与更正备份。禁止批量清空 `data/`、`artifacts/` 或 `research/selection_lab/`。人工结案须有明确主体、案号、可用时点和原件。风险起点是 2026-12-16，不能随版本重导。P01 已永久归档，禁止运行、回退、补跑或重发。独立插件不提供正式信号。
- 正式入口只读正式数据，不依赖 `tests/`、`archive/`、`research/`、`artifacts/` 或历史报告。报告收益时附[数据限制](docs/A21337_VALIDATION.md)。模拟结果不能证明真实成交、保证盈利或排除过拟合。

## 离线检查

Windows 项目根目录 `E:/quant-dragon`，路径参数用正斜杠。`doctor`、`audit`、`replay` 均需相应交接原件、正式底稿与行情快照。以下命令不访问远端，不发布。

```powershell
$p = 'E:/anaconda3/python.exe'
& $p -B -m online status --json
& $p -B -m online doctor --json
& $p -B -m online audit --json
& $p -B -m online replay --date 20261216 --json
& $p -B -m online replay --date 20261217 --json
& $p -B -m online replay --date 20261218 --json
& $p -B -m pytest -ra
& $p -B scripts/check_project_isolation.py --offline
& $p -B scripts/gen_scripts_index.py --check
& $p -B scripts/gen_strategy_tables.py --check
& $p -B -S -m tests.release.tables --check
& $p -B -m tests.release
& $p -B -m tests.gh45
```

只刷新文档时可用 `scripts/gen_strategy_tables.py --write`、`scripts/gen_scripts_index.py` 和 `-m tests.release.tables --write`，后者只刷新冻结的 v4 历史表。禁止用重算结果覆盖研究证据。

[状态](docs/STATUS.md) · [规则](docs/A21337_STRATEGY.md) · [验收](docs/A21337_PRODUCTION.md) · [任务交接](docs/A21337_HARNESS.md) · [飞书](docs/A21337_FEISHU.md) · [验证包](tests/gh45/README.md) · [文档地图](docs/INDEX.md)

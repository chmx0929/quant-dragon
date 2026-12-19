# Quant-Dragon 项目入口

2026-12-19 上海时间离线核对，最新封存日 2026-12-18。本机现行代码 **`a21337_limit_v4`**，参数指纹 **`bf664a9aff884408`**。v4 已于 **2026-12-17T21:19:08+08:00** 在 17 日封存原件上完成一次性首次运行（空仓计划）。当前任务为单股模型计划、盘前核验和模拟账。用户维护 DeepSeek Harness 定时任务，系统不连接券商。

## 运行边界

- [统一入口](scripts/a21337.py)及 `python -m online` 指向 [online/a21337](online/a21337/)。无参数只读。开发和验收只用下方离线检查，不运行正式任务或远端补表。
- 唯一活跃链为 `data/live/a21337/plan_20261216.json` 的 v1 原件 → `limit_v3/` 17 日原晨核（`9b45d149…`）→ `limit_v4/plan_20261217.json`（v4 首次运行，实际 `created_at=2026-12-17T21:19:08+08:00`，空仓）→ `limit_v4/` 18 日起的档案。`limit_v3/plan_20261217.json` 与 17 日原快照同群/风险证明只作历史证据，不参与 18 日承接。18 日 09:00:10 已承接 v4 首跑空仓，20:00:26 已封存首份常规 v4 计划，下一执行日为 21 日，空仓。禁止回填晨核、跨缺失计划、改写旧摘要、从研究或飞书反建凭据。
- 单仓，收盘结算后空仓才选第一名。同群截至 T−1，清洗原池的 323 个业务概念及业务 ETF、期货分别命名。领涨首名相对前五日复权均价涨幅不足 5% 就跳过，不递补。领涨买价严格低于次晨参考价的 99.50%，突破严格低于参考价。按整分向下取满足严格不等式的最高价格。
- 分支分别保留最近 12 笔已平仓个股复权收益。满 12 笔且复利为负时预留 25%，其他 50%。必须来自已确认的模型卖出，禁止导入回测热启动。缺少前序历史、持仓或现金对不上时停下核查，不得自动清零。
- 可申报晨核须在 09:23 前完成飞书写入回读并保存本地确认。缺失时取消新增、原待卖延续。T+1，严格穿价，停牌和封死跌停延卖。真实委托与模型差异先人工对账。只向[专用工作簿](https://my.feishu.cn/sheets/EnCLsqYW9hzwGjtXLzAc2Hfjn5e)按年追加限价晨核、计划和持仓，禁止修改旧行。限价漏斗整页换期。v4 首跑计划及持仓以 `plan_20261217_v4` 独立行键保留 v3 原 `plan_20261217` 行。旧版非限价页已于 2026-12-17 清理，仅保留限价四类年度页；删除前备份在本机 `artifacts/feishu_cleanup_20261217/`。另有只读研究明细页 `v4回测逐笔`（2026-12-18 新建，主区间 107 笔按卖出日倒序，非任务写入页）；当前 `限价漏斗YYYY` **只保留最新基准日**，列为 `基准日、层级、约束条件、剩余股票数、剔除股票数、对应股票、说明`（档案/序号/策略/指纹/档案校验列已删），每行一层（分支判断→基础池→风险后→量价→同群→条件→市场门→**排序层→v4新门槛**→最终），逐行注明约束、剩余/剔除数，最后非 0 层列出对应股票；排序只对通过市场门的候选按既定公式取第1名，v4新门槛只对高相关领涨第1名复核相对前五日均价≥5%，不足空仓不递补；基准日是计划信号日 T，新日期整页替换旧期。
- 保留原始行情、公告、风险起点和全部封存成交。禁止批量清空 `data/`、`artifacts/`、`research/selection_lab/`。人工解除必须有明确主体、案号、已知时点和原件。风险起点固定在 2026-12-16，不能跟随策略版本重导。P01 已永久归档，禁止运行、回退、补跑或重发。独立插件不作为本机线上信号来源。
- [历史复核与数据限制](docs/A21337_VALIDATION.md)须随收益一起报告。模拟表现不能证明真实成交、保证盈利或排除过拟合。正式入口只读正式数据，不可依赖 `tests/`、`archive/`、`research/`、`artifacts/` 或历史报告。

## 离线检查

Windows 项目根目录 `E:/quant-dragon`。使用 `E:/anaconda3/python.exe`，路径参数用正斜杠。`doctor` 需要真实交接原件，`audit` 和 `replay` 还需相应原始快照。以下均不联网、不发布。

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
```

只刷新说明时使用 `scripts/gen_strategy_tables.py --write`、`scripts/gen_scripts_index.py` 和 `-m tests.release.tables --write`。禁止用重新生成的研究结果覆盖旧版证据。

[状态](docs/STATUS.md) · [首跑核验](docs/A21337_V4_AUDIT.md) · [规则](docs/A21337_STRATEGY.md) · [验收](docs/A21337_PRODUCTION.md) · [任务交接](docs/A21337_HARNESS.md) · [飞书](docs/A21337_FEISHU.md) · [验证包](tests/release/README.md) · [文档地图](docs/INDEX.md)

# quant-dragon 记忆（速查 v11·P01 在线）

> 全文与全部废弃证据 → `archive/MEMORY-verbose-20261205.md`；策略 `docs/V7_STRATEGY.md`；状态 `docs/STATUS.md`；流水 `YYYY-MM-DD.md`；审计 `docs/AUDIT_FULL_*.md`。
> 四条底线：数字现算（取不到写「—」）；口径/时点/降级如实标注；合成数据不得冒充回测口径；换池换口径须报代价。

## 0. ★★★ 现行档案（P01，覆盖下文一切旧数字）

- `RULE_PROFILE=p01_net`，`RULE_EFFECTIVE_DATE=20261208`。基准 `reports/v7_base_latest.json`：
  **156 笔平仓 / 0 期末 / 毛 +14715.70% / 净 +8221.63% / 已实现回撤 26.79% / 日净值 36.18% / 胜率 46.79%**。
  分年（毛盯市）2022 +20.54%(38)｜2023 +5.59%(13)｜2024 +160.10%(19)｜**2025 +1071.32%(49)**｜2026 +282.07%(37)。
  剔最赚 3/5/10 笔 = +201.54/+82.58/**−32.41%**。⚠ 含事后名单与开盘全额成交；真实竞价容量下只有 **+250.87%**（10 万/5%/禁同开盘换仓）。
- **P01 六条规则不在 `as_backtest_args()` 里**，由研究 harness 注入（`v7_alignment_entry.EntryFilter` + `v7_ma_exit.OfficialExit` + `exit_risk_factorial.risk_flags`）⇒ **`as_command()` 不等价**。复现只能用 `V7.repro_command()`；doctor 已双行输出并告警。
- **参数指纹**：`V7.params_snapshot()['sha256']` 已写进基准 `meta.params_snapshot`（现值 `d9fe2373ba99ea43`）。自检锁「产物指纹 == 现算指纹」⇒ **改 config 不重跑基准立即红**。这是 `RULE_FREEZE_DATE` 从标签变制度的最小实现。
- **P01 生效卖点（六条）**：个股收盘<MA5｜个股放量下跌（额>前5日均额×1.5）｜个股失守 MA5/10/20 多头｜板块失守 MA5/20/60 多头｜持仓最高收盘回撤≥5%｜持有满 3 交易日。
  **已关闭**：`market_break`（大盘破 MA7 全清）｜`stock_break`（个股破 MA7）｜`sector_weak`／`sector_dump`／`sector_drop`。情绪>95 时六条**全部**暂缓（旧文档「2~6 暂缓、大盘不受影响」是前代口径，已废）。
- **收益结构（卖点归因）**：`max_hold` 73 笔均值 **+11.12%**/胜率 83.6%；`stock_break_ma5` 26 笔 **−4.59%**/胜率 3.8%；**最赚 10 笔全部 max_hold 出场** ⇒ 右尾在「3 日定时器」，止损只切小亏。平均持有 **2.83 日**；卖后 5 日漂移 +0.05%/中位 −0.57% ⇒ **卖点没卖早**。
- 五件套现值：`selftest` **1349**、`smoke_v7` **24**、`smoke` 32（旧链路）、`pytest` **231**、doctor/层表/索引 ✓。
- 下文出现的 107／886／1047／515／796 等基准**全部作废**，只作代次留痕，不可相减相乘。

## 1. 环境 / 时点
- 回测与脚本一律 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦）。>2min 任务后台 + `> artifacts/xxx.log 2>&1`，**不套 `| tail -n`**（管道读 EOF 才输出 ⇒ 像卡死）。临时产物写项目内（Git Bash 的 `/tmp` ≠ Read 路径）。
- 「严格早于」≠「含当天」⇒ `latest_completed_trading_day()`。
- `as_of` 四分支（`engine.pick.resolve_context`）：盘前=T-1+关叠加／竞价·盘中·未发布=今天+开叠加／16:30 后=今天+关／非交易日=最近已完成+关（`selftest._exec_path_checks` 锁死）。
- 「本次产物」不许靠文件名排序猜 ⇒ 解析 `engine.pick` stderr 的 `[pick] → <path>`。当日行情为空 ≠ 无信号 ⇒ raise（退码 4）。日期一律 `resolve_trade_date()`，`20xxxxxx` 字面量先怀疑写死。

## 2. 参数与口径（单一源 `config/v7.py`）
- 所有入口读 config；`quant_v7 doctor` 用 ast 比对 argparse 默认值，不一致退码 3。**改策略先改 config 再跑 `v7_review`。**
- 两条市场级门槛属策略本体：`MIN_AMT=1e8`（个股成交额地板）、`MIN_LIMIT_UP=50`（信号日全市场涨停家数，只挡买不挡卖）。必须在 `as_backtest_args`／`as_command`／`v7_review`／`pick_v7` 四处同时存在。
- ★★ **「参数有了但消费方没接」已复发 5 次**（`--max-mv`／`as_command` 漏 `--second-entry-days`／`v7_review` 手拼参／`--dump-vol-mult`／**P01 整套规则绕过参数源**）⇒ 往 `as_backtest_args()` 加键必须同改 `as_command` 与 `v7_review`。第 6 形态是**清单不校验存在**（见 §3 定时任务）。
- 代码段排除唯一源 `config.EXCLUDE_PREFIX` + `is_excluded_code()`，现值含 `("688","689","300","301","8","4","920")`（漏 301 曾美化回撤 7.4pp、漏 920 六笔撑 2025）。
- 主板 ST 涨跌幅 2026-07 起 ±10%（「pct>6% 排 ST」只对 2026-06 前成立）；创业板 ST ±20%。PIT 名称表 `data/alt/name_pit.pkl`。
- 排序键唯一实现 `engine/v7_rank.py::rank_key()`；**insec 第二键 = 板块内当日涨幅「最弱」**。
- `DISABLE_SELL_RULES` 现在**拒绝未知规则名**（`parse_disable_rules()`，fail-closed），且 `trail_give`/`max_hold` 也已受它控制。

## 3. 漏斗 / 交付 / 卫生
- 漏斗每天必产出（0 候选也出）`reports/v7_funnel_<as_of>.json/.html` + 推送「## 漏斗」；mode `full`／`gate_blocked`（不伪造链路）；自校验「各层剔除和+存活==全库」否则退码 6。实证 20261202：S18「上穿 MA7」437 只只过 6 只 ⇒ 0 候选主因是市场没突破。
- 唯一入口 `scripts/quant_v7.py run`。产物 `data/live/v7/pick_<as_of>_<HHMM>.json`、`reports/exit_v7.json`、`reports/push/daily_*`、`logs/quant_v7.jsonl`。
- 卖点两入口、阈值单一源 `EXIT_*`：`exit_v7`（收盘权威）＋`check_sell_v7`（盘中**只提示**，唯一调用方 `sector_hourly.py`；删前先解依赖，selftest 有锁）。台账唯一事实源 `v7_fills.jsonl` → `v7_reconcile.py` 对账 `v7_positions.json`。
- ★★ **定时任务：清单已下沉 `config/v7.py::SCHEDULE`**（唯一事实源，7 个任务：20:00 主链路／09:00 晨间 push／10:30·11:30·13:30·14:30 盘中巡检／周五 16:00 复盘）。`quant_v7.py schedule` 读它并**显式声明「不校验任务是否仍在平台上」** —— 2026-12-08 实测本机 automation 列表为空、主链路自 12-06 22:53 起静默停跑 3 天，而旧 `schedule` 照旧打印 08:05/08:25 + 三个已死的 ID。**任何"自动跑"的结论都必须先 `automation list` 核对。**
- Windows 计划任务 `\quant-dragon-feishu-track`（每 5 分钟）**已停用**：其 `sheet_id=4e1498` 所指页签在 12-06 表格合并时被删，写入恒回 `90215 sheetId not found`。`feishu_track_sheet.py` 现已先查页签、失效时给明确诊断（`--create` 重建独立表 或 停用）。
- **改模块后五件套**：`selftest` + `smoke_v7` + `smoke` + `gen_strategy_tables --check` + `gen_scripts_index --check`，外加 `quant_v7 doctor` 与 `pytest`。改 `scripts/*.py` docstring 或增删脚本必重跑索引器（会按引用把 C 升 B）。★ 改一行也得 `ast.parse` 验（曾留 `,,` 语法错，正是每日推送那一步）。
- **改内核/卖点后必须「逐笔全等」验收**：重跑官方复现与 `reports/v7_base_latest.json` 比 (c,d,x,ret) 元组全等。parity 取有信号日（20261130 有判别力；20261201/03/20261127 空信号日 PASS 无判别力）。
- 输入为空禁止回退「内置样例」（10-27 事故）⇒ fail-closed 到空。Chrome 无头：`--screenshot=` 用绝对 ASCII 路径、中文走 `file:///`、只拍首屏。

## 4. 参数曲面与随机对照（结论：别再单点调参）
- 20 个变体里除成交额地板外无一提高累计收益；涨幅 6.5%（+608%）是**单点尖峰**（6.25/6.75 均 ~350%）；量比 1.2→1.25 掉 320pp。
- `MIN_SEC_RET5` 14 档全扫 = 365/479/672/507/720/**834**/660/465/370/399/464/84/158/19，相邻摆动 200~400pp 而笔数只差 7~35 ⇒ **75~112 笔内不存在可证实的稳健最优点**。
- **安慰剂（随机选股 10 seeds，过滤不变只随机"选谁"）：26.6~624.7%，中位 179.2%；策略高于全部种子，回撤也更低** ⇒ 排序键（板块强度→板内最弱）是主要 alpha。
- bootstrap：p05→p95 跨 20 倍以上 ⇒ **估计极不确定，别拿 +14715% 当预期**。
- 成本口径：内核 `COST=0.0026` 是裸字面量，`fees.py` 实算往返 **0.369%**；报收益一律用 0.369。

## 5. 已证伪 / 不要再提（省得反复重测）
- **更早发现板块启动**：全部为负（−209~−527pp）。**滞后性本身是 alpha**（买入距板块上穿 MA7 中位 7.5 日）。
- **盘中提前卖**：8 变体全差；2026-12-06 上线的 14:45 任务同日删除。唯一路径 = 收盘判定 → 次日开盘。
- **固定止损**：砍右尾（最赚 10 笔全由 `max_hold` 出场）。`EXEC_STOP_LOSS=0` 不动。
- **关概念门槛（`CONCEPT_MODE=0`）**：86 笔 / 回撤 62.99%，2025 由 +32.7% 变 −32.5% ⇒ **核心闸门，别再当改进项提**。
- **二次上车**：+1494.47% 已证伪。**市值**不是 alpha（仅风控）。**共振/资金流**已证伪（多概念同涨=追高）。
- **突破形态本身零 alpha**：同日「上穿MA7+涨>6%+额≥5000万」池内随机 +0.349% ≈ 全市场 +0.345%，策略 +3.30% ⇒ alpha 全在六层过滤+排序。
- **「每年都涨」不是异常**：年度 z +0.85~+1.84；无 alpha 下「5 年全正」概率 65.4%。

## 6. 纪律
- ★★ 对外必带：**回测高位不是预期收益**；156 笔仍薄，剔最赚 10 笔为 **−32.41%** ⇒ 一律按「方向性证据」表述，不承诺收益。
- ★ 文档卫生：「同一常量下并存互斥结论」「旧口径当现行」= **P0 级误导**。改文档必须实跑核准数字，且必须同时扫 `feishu_*` 对外页签。**`V7_PLAYBOOK` 是照着下单的手册**，现已有 2 条自检锁把它钉在 config 上。
- 审计方法论：① 尾部依赖必须同档位比较；② 「多组结果逐笔全同」先怀疑改动没生效；③ 报改进必报差异笔数；④ 探针用 `read_bytes/write_bytes`（`read_text` 在 Windows 把 LF 写 CRLF）。
- **「两侧一致」≠「口径正确」**（D7 单位错四处同错、实盘回测逐年对得上）⇒ 必须有单位守卫。
- 单次回测不可信（随机 selector σ13.8pp）⇒ `--seeds 20` 起步，<1σ 写「不可分辨」。

## 7. 剩余真空间
① **`max_hold` × `trail_give` 二维加密扫描**（现网格只有 max_hold{0,3,6} × trail{0,5,10}，而 73/156 平仓与最赚 10 笔全由它决定）⇒ 唯一能同时动右尾与左尾的参数。② P01 缺成文 kill-switch（2025/26 参与选参，无样本外）。③ 买点「板块滞后天数」分箱（测更晚，不测更早）。④ 「同板块同日候选数（稀缺性）」作排序或过滤。⑤ 把 P01 六条规则下沉进 `topdown_v9` 的 argparse（下沉后 `as_profile_args()` 应为空 dict）。

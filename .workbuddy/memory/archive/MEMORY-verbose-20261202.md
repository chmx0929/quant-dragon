# quant-dragon 项目记忆（速查·已压缩）

> 全文归档 → `.workbuddy/memory/archive/MEMORY-verbose-20261106.md`（含 54 条坑位全文、11-05 结构性变更细节）；
> 研究 → `RESEARCH.md`；取证 → `FINDINGS.md`；流水 → `YYYY-MM-DD.md`。
> ★ 纪律不作门禁。四条底线：数字现算（取不到写「—」）；口径/时点/降级如实标注；合成数据不得冒充回测口径；换池换口径须报代价。

## 1. 环境
- 数据/回测一律 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦）。
- 长任务（>2min）走后台 + `> 项目内日志 2>&1`，**不要套 `| tail -n`**（管道读到 EOF 才输出 ⇒ 界面像卡死，且丢掉结论段）。`run_auto_<date>.out` 是**外部重定向产物，脚本自己不写**。
- 含反引号/代码片段用 Edit/Write，别塞 bash 双引号。

## 2. 时点/as_of（最易错）
- 「严格早于」≠「含当天」：求最近已完成交易日用 `latest_completed_trading_day()`，别用 `prev_trading_day()`。
- `as_of` 四分支（`engine.pick.resolve_context`）：盘前=T-1+关叠加／竞价·盘中·未发布=今天+开叠加／16:30 后=今天+关／非交易日=最近已完成+关。由 `selftest._exec_path_checks` 锁死。
- 「本次产物」不能靠文件名排序猜 ⇒ 从 `engine.pick` stderr 的 `[pick] → <path>` 解析。
- auction/intraday/closing 不得跑「当日涨停梯队」：`should_skip_ladder()` 只在 `as_of` 就是今天时跳过。
- 当日行情为空 ≠ 无信号 ⇒ `raise`（退出码 4）。
- ★ 脚本里出现 `20xxxxxx` 日期字面量先怀疑写死（2026-11-14 事故：`concept_ladder.py` 写死 20261109，
  自动化照常 exit 0，梯队产物停在两周前）。日期一律走 `resolve_trade_date()`，回退要写进产物。
- `DATA_PENDING_DATE` 不能只写不读：计划书/推送必须经 `data_pending_note()` 展示「本次是 T-1」。
- 资金流否决必须发生在**候选进池前**（`flow_veto_candidates` + `build_orders(exclude=)`）；
  截断到 `DAILY_TOP_N` 后再否决，会把「换下一只」变成「当日 0 推荐」（2026-11-14 修）。

## 3. 选股/风控
- 可下单闸门 = **风险预算**（止损≤`MAX_RISK_PCT` ∧ 止盈≥`MIN_REWARD_PCT`），非盈亏比；`rr_ratio` 只展示。
- 四条件 ABCD 是**参考列、不参与入选**；提升为选池优先级实测 **−34.53pp**。每题材 1 只 + 组内量能优先。
- 策略常量单一源 `config/strategy.py`（TP6.0/STOP12.0/HOLD120/PLAN_PER_THEME 1/**MAX_POS 3**，2026-11-11 由 20 下调）。线上 `STOP_ATR_MULT=12.0`（灾难刹车）、`SELECT_MODE=SELECTOR_SMALL`、`POSITION_MODE=equal_weight`（3 仓等权）。
- 「一股多题材」仅方向性证据，代价是组合回撤 22.86→30.42%。题材不在启动/发酵期 → 不给买入推荐（仅提示，不阻断）。

## 4. 数据/接口
- 盘中 `daily/limit_list_d/kpl_list(今日)` 全 0 行 ⇒ 基准日回退。`pro.news()` 不可回补（用 `major_news`）。
- MCP「已授权」≠ 业务可用 ⇒ 业务探针失败即判不可用；`pandadata` 仍 200103（`auth_status` 正常，极易误判）。
- 题材名→同花顺指数须 `theme_map.THS_VERIFIED` 钉定 + 机器校验，任一不过 fail-closed；精确同名跨市场更危险（曾把中国香港 871011.TI 当 A 股）。
- `fina_indicator` 与 `income/cashflow` 更新不同步 ⇒ 比率用最新期、绝对额退最近齐全期并标注；投资活动现金流字段 `n_cashflow_inv_act`。
- 推荐数随数据完整度递增（19:43→4、20:34→5、21:01→7）⇒ 收盘后越晚越完整。
- 回测 universe 无 PIT ⇒ 绝对收益降级为相对结论；成分快照必须带 `.vintage` sidecar（后缀不得以 `.json/.jsonl` 结尾）。

## 5. 产物冻结/卫生
- 派生物须带口径指纹；`datahub/freeze.py` + sidecar `<artifact>.fingerprint`。跨日重写默认拒绝 + 记 `data/freeze/conflicts.jsonl`。
- ★ **派生看板必须从「当次」产物 JSON 重新生成**（2026-12-02 踩）：`reports/v7_funnel_*.html` 由 `artifacts/_gen_funnel_report.py` 读 `artifacts/v7_funnel_<date>.json` 生成。`pick_v7._LABELS` 早改成正向文案，但 JSON 没重生成 ⇒ HTML 照抄旧 JSON 的反向措辞（「涨量 ≤ 跌量（保留：…）」），看板与代码说的不是一回事。**改文案/口径后：先 `pick_v7 --funnel-out` 重写 JSON，再跑生成器。**
- 冻结拒绝后所有派生形态（JSON/HTML）必须跟随**磁盘旧版**，否则同一交付件两形态数字打架。
- 重算优先于历史封存：`theme_pick_<date>.json` 用 `force=True`；原文留档 `data/live/pick_<date>_<HHMM>.json`。⚠ as_of 错会永久覆写旧档。
- `reports/theme_pick_*.json` / `playbook_*.json` 连 `.fingerprint` **一律不得删**。
- 改 `scripts/*.py` **模块 docstring** 后必须重跑 `gen_scripts_index.py`（`scripts/README.md` 收录 docstring）。
- **输入为空时禁止回退「内置样例」**（10-27 事故：picks=0 时回退硬编码旧名单 ⇒ 结论与「可下单 0 只」矛盾）。兜底一律 fail-closed 到空；口径文案读 `context.json.moment`（字段 `ladder_stale_days`）。判据：结论与选股矛盾 ⇒ 先查分析层回退。

## 6. 交付约定
- ★★ 2026-12-01 起线上唯一方案 = **v7 自上而下**（`docs/V7_STRATEGY.md`）。旧 LGBM+题材低吸链路（`daily_panorama`/`quant_system.py`）已下线，归档 `archive/old_quant_system_20261201/`。
- ★★ 自动化唯一入口 = `scripts/quant_v7.py run`（9~15s）：数据守卫 → 增量刷新 → `pick_v7.py --types B --cache` → `exit_v7.py`（持仓卖点）→ 推送 → 留痕。产物：`data/live/v7/pick_<as_of>_<HHMM>.json`、`data/live/daily_<run_date>.json`、`reports/exit_v7.json`、`reports/push/daily_<as_of>.md|json`、`logs/quant_v7.jsonl`、`data/live/paper_v7.json`。
- v7 快照**不得**写回 `data/live/pick_*.json` 根目录：旧工具（smoke/插件）按「最新 pick」读，1.9KB 新结构会让它们崩。
- 每日只新增 1 只（回测 best = 候选第 1 名，gain>=0 过滤）；**仓位 = `MAX_POS=1` 即单只满仓 100%**（不是 1/3、不是 3 仓），止损 `EXEC_STOP_LOSS=0`（不设）、无时间止损，卖点全交给 6 条规则。
- ★ **买点两条规则的归位（2026-12-01 P0，`selftest._v7_entry_checks` 8 项锁死）**：
  · `gain_since_low >= 0` 必须在**策略层 `pick_v7.py`**（`if gain < 0: continue`），`quant_v7._pickable()` 只是双保险。删掉它：独立信号 +2.09%→+1.32%/笔，1 仓组合 +807.4%→+376.0%（新池：+770.52%→+298.14%）。
  · 次日高开放弃线 = `config.ABORT_OPEN_GAP_PCT=9.5`，`pick_v7` 输出 `signal_close`/`abort_open_above`，推送印「开盘价 ≥ XX.XX 元则放弃」；别退回「涨幅 ≥ 9.5% 自己算」的文案写法。
- `pick_v7` 里 **`--max-pos`/`--stop-loss` 仍空转**（选股不分仓位，仓位/止损由执行端负责）；但 `--max-mv`/`--mv-min`/`--min-amt` 已于 2026-12-01 真正生效。
- 定时任务（2026-12-01 换入口，rrule 未改）：`418eaa57` 工作日 08:05 `quant_v7.py run`；`f0d20b40` 08:25 补跑守护（判据 `daily_<今天>.json` + `push/daily_<as_of>.md`）；`32a182cd` 周五 16:00 `v7_review.py`。`9ee626c0`（18:30 台账）已不存在。
- 回测：**同输入同参数可复现（trades 哈希一致），跨 ETF 版本不可复现**——`fetch_industry_etf.py` 用 `datetime.now()` 选「近 40 日成交额最大」代理 ETF 再回填历史（PIT 违规），换一版 pkl 累计可差 212pp。**当前基准 108 笔 / 48.1% / +2.503%/笔 / +770.52% / MDD 42.69%**（B only + entry_ma28=1 + 行业 5 日涨幅≥1% + 行业强度排序 + max_mv 800 亿 + 每日 1 只 + **1 仓** + 排北交所 + PIT-ST；2022-01~2026-12-01，含成本 0.26%，年化 55.5%）。**三套基准不可混算**：① 当前 108/+770.52%/42.69%；② 旧 110/+807.4%/49.98%（**含 6 笔北交所**，2026-12-01 深夜作废）；③ 更旧 111/+610.9%（`max_mv` 未生效）。3 仓对照：230 笔 / +304.9% / 24.0%。文档 +329.2% 勿引用。3 仓对照：230 笔 / +304.9% / 24.0%（早期 249 笔/+293.0%/23.6% 已作废）。文档 +329.2% 勿引用。
- ★ **+770.52% 是历史区间上限值，不是预期收益**：旧池全区间提升（610.9→807.4）几乎全来自 2022 年 3 笔替换（华能水电 600025 **+3.43%** 被 800 排掉/1200 放回；600805 −1.73%、600858 −1.64% 因持仓错位消失；长安汽车 000625 **1818 亿 −16.02%** 在 800/1200/1500 **三档都排掉**）在 1 仓复利下放大成 63.5pp。分年 2022 +15.5%(20) / 2023 +51.3%(17) / 2024 +90.7%(19) / 2025 +3.3%(34) / 2026 +116.8%(20)。
- ★ 共振/资金流已证伪（**旧基准** +610.9%）：概念共振数排序 −14.9%、共振≥2 过滤 −8.3%、ETF 份额排序 +517.4%（回撤 38.2%，不显著）、份额≥0% 过滤 +177.2%、量能排序 +52.6%。⇒「多概念同时上涨」是追高指标；`sec_vol_ratio`/`sec_share_chg5` 只进产物不参与排序。ETF 份额数据在 `data/etf/industry_etf_share.pkl`（50 只，`artifacts/_fetch_etf_share.py` 可重跑）。
- ★ **卖点有两个入口，阈值单一源**：`scripts/exit_v7.py`（收盘权威口径、可 `--date` 复现、由 `quant_v7.py run` 调用并进推送）＋ `scripts/check_sell_v7.py`（盘中实时巡检，**未在调度平台**，手动跑）。阈值只在 `config/v7.py` 的 `EXIT_*`（1.3 / 2 / -2.5 / 7）；`selftest.py::_v7_exit_checks`（16 项）锁死「两脚本都读 config、无裸硬编码、**回测 topdown_v9 的硬编码值与 config 一致**」。曾出现 check_sell_v7 只有 5 条（缺板块放量下跌）导致同一持仓两处结论不同 ⇒ 建新脚本前先 grep 现有实现。
- ★ **定时任务有两套，别混着核对**（2026-12-01 19:50 用户澄清，此前误删过一次）：
  · **WorkBuddy automation（本机平台，`automation list` 实测 3 个）**：`418eaa57` 工作日 08:05 `quant_v7.py run`；`f0d20b40` 08:25 补跑守护；`32a182cd` 周五 16:00 `v7_review.py`。
  · **deepseek harness（用户侧环境，另一套，本机平台查不到 ≠ 写错）**：09:00 选股推送+记账 / 09:20 守护 / 10:30·11:30·13:30·14:30 `sector_hourly` / 11:00·14:30 `check_sell_v7`+持仓同步 / 21:00 `quantbox_refresh`。
  · ⇒ **盘中卖点巡检只在 deepseek harness 里有**；两套跑同一策略同一份 T-1 数据，首选应一致，不一致先查哪边没刷到最新行情。对照表见 `docs/V7_PLAYBOOK.md` 第四节。
- ★ 参数单一源 = `config/v7.py`。`pick_v7`/`quant_v7`/`topdown_v9`/`v7_review` 全部读它；`quant_v7 doctor` 用 ast 解析 `pick_v7` 的 argparse 默认值，与 config 不一致 ⇒ 退出码 3。改策略先改 config，再跑 `v7_review`。
- ★ **可选闸门四个常量（2026-12-02 夜归位）**：`MARKET_AMT_MIN_YI=0.0`（上证成交额下限，市场级）／`MARKET_MA=0`（**实盘**大盘闸门，关闭）／`MARKET_MA_BACKTEST=7`（**回测**口径 = 文档硬性条件）／`MIN_LIST_DAYS=0`（次新过渡）。全部默认 0 ⇒ 不改基线。
  · ↑ 之前这四个只以 argparse 默认值存在于 `pick_v7` 与 `topdown_v9`（各写一份），config 无字段、`doctor` 比对漏项、`selftest` 零覆盖。
  · ★ **已知不对称：大盘闸门回测 7 / 实盘 0**。`docs/V7_STRATEGY.md:74` 写「硬性条件 上证收盘>MA7 才开仓」，卖点「大盘破MA7」占 51 笔（最大一类）⇒ 回测对、实盘偏离；但 `topdown_v9.py:580` 实测「entry-off 与 on 交易笔数完全相同」⇒ 开仓闸门被板块层覆盖，属**隐式等价**，未擅自改生产。`selftest._v7_param_source_checks`（11 项）锁死这个不对称，单边改动立刻红。**若要统一成 7 必须重跑基线。**
  · `topdown_v9` 的 `--market-gate`（"on"）／`--min-mkt-amt`（0.0）／`--market-ma28`（0）仍是无 config 的裸默认值，未处置。
- ★★ **代码段排除唯一源 = `config.EXCLUDE_PREFIX` + `V7.is_excluded_code()`**，`pick_v7` 与 `topdown_v9` 共用。
  现值 `("688","689","300","301","8","4","920")`。**曾两次漏段**：① 漏 `301`（7 笔违规交易把回撤美化 7.4pp）；
  ② 漏 **`920`（北交所新段）—— 2026-12-01 深夜才发现**，旧基线 110 笔里 **6 笔是北交所**（合计复利 +9.53%，
  其中 920021 +25.94% 撑起 2025 全年）。359 只 920xxx 里 357 只在 `industry_map.pkl` 有行业分类 ⇒ 真能进候选池。
  改这一个元组必须同时跑两处调用方 + `selftest._v7_universe_checks`（7 项锁死）。
- ★ **PIT 名称表 `data/alt/name_pit.pkl`**（`namechange` 14284 段 / 5930 只，构建器 `artifacts/build_name_pit.py`）。
  回测 `--st-pit 1`（默认）按**信号日当时名称**排 ST/退，实测 **0 笔变化**（挡 7192 候选日但从未改第 1 名）。
  ⚠ 实盘**本来无前视**（信号日=今天，当前名称即 PIT），别再说「实盘用今天名字判历史」。
- ★★ **主板 ST 涨跌幅在 2026-07 由 ±5% 放宽到 ±10%**（数据事实）：逐月 `max(pct_chg)` 2022-01~2026-06 恒
  5.1x~5.6%、`pct>6%` 样本恒 0；2026-07 起跳 10.3x~10.9%。⇒「pct>6% 结构性排除 ST」**只对 2026-06 前成立**，
  此后 ST 过滤才是承重门。创业板 ST 限 ±20%（别拿主板的 ±5% 口径去算 300/301，我会算错过一次）。
- 「只做最强」的实证：硬过滤 top N 行业全负（N=1 无交易/N=3 −8.6%/N=5 −21.0%）；阈值 `min_sec_ret5` 单峰，取 0（+293.0%/23.6%），不取峰值 1（+304.9%）。
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py`+`smoke.py`+`gen_scripts_index.py --check`。

## 7. 实证结论（全文 `RESEARCH.md`）
- 30 分钟/1 分钟粒度对买入价/选股已证伪，不要再试。
- 单次回测数字不可信（随机 selector 20 盐化 σ13.8pp）⇒ `--seeds 20` 起步，<1σ 写「不可分辨」。
- 正确标签 = `1[挂单成交] × 反弹至止盈`；凡「因子无效」先怀疑标签。胜率须带段：`small` IS 74.0% / OOS 58.7%。
- 巡检常见误报：0 字节 `__init__.py`、`ALERTS.md` 按需生成、裸 import 的命名空间包。
- ★ **市值（total_mv）不是有效选股因子，不要当 alpha 用**（2026-12-01 首次真正验证）：
  `800e8` 从 `topdown_v1` 起就在默认值里，但 v1~v10 `--max-mv` 全空转、v9 只读重复的 `--mv-max`(默认0)、
  `pick_v7` 零引用 ⇒ **5 年从未真正生效过**。分箱 264 笔（`--max-pos 50` 去路径依赖）无单调性：
  0-50亿 +2.74% / 50-100 **−0.19%** / 100-200 +3.33% / 400-800 +3.43% / 1500-3000 −4.90%(7笔胜率0%)。
  >800 亿 12 笔胜率 17%、均值 −1.62%，但置换检验 **p=11.7%** 不显著。
  **阈值不可优化**：14 档细扫只 5 个解，1200~2000 完全等价（+870.94%），其优势仅来自
  「放回华能水电 1181亿(+3.43%)、仍挡长安汽车 1818亿(−16.02%)」这两只票 ⇒ 用收益符号反推阈值。
  样本外（2024-07起）最优档换位：**800=+183.1% > 1500=+169.1% > 0=+160.8%**。
  ⇒ 结论：**800 保留为风控约束**（事前先验 + 样本外不劣），**不引入为收益来源**，别调阈值。
- ★ **v7 邻域已证伪（2026-12-01 深夜全部在新池重跑，基线 108 笔 +770.52%）**：
  去掉 `gain≥0` **+298.14%**｜大盘 MA7>MA28 闸门 **+99.77%**｜放开创业板 300/301 **+185.86%**｜
  卖价改次日开盘 **+523.46%**｜排序次键低位优先 +642.55%｜卖点加 1% 缓冲 +607.86%｜
  候选密度 breadth **±0pp（逐位相同，方向关闭）**｜成交额 1 亿 +669.4%（旧池未重跑）。
  ⇒ 7 个方向全是往回走，参数已收在局部最优；想改阈值先看 `docs/STATUS.md` 第四节。
- ★ **两个口径必须并列引用**：回测（卖价=触发日收盘）**+770.52%** vs 实盘可得（卖价=次日开盘，去同 bar 前视）**+523.46%**；
  差 **247pp** 是"同 bar 前视"的代价（旧池口径 170pp，剔除北交后缺口更大），别只拿 +770.52% 定预期。
- ★ **持仓画像（110 笔实测）**：平均持有 2.6 交易日、中位 2 天、45/110 笔 T+1 次日即卖(40.9%)、
  持仓占用仅 **24.2%** 交易日（76% 空仓）、107/110 笔不同标的（几乎不重复做同一只）。
  ⇒ 这是"隔夜~2日"超短策略，不是"数日至十余日"；空仓资金放逆回购约 +1.1%/年，是唯一确定为正的改进。

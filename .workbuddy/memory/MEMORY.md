# quant-dragon 记忆（速查 v8·v7 唯一在线）

> 全文（含全部数字与坑位）→ `.workbuddy/memory/archive/MEMORY-verbose-20261203.md`；策略 → `docs/V7_STRATEGY.md`；状态 → `docs/STATUS.md`；流水 → `YYYY-MM-DD.md`。
> 四条底线：数字现算（取不到写「—」）；口径/时点/降级如实标注；合成数据不得冒充回测口径；换池换口径须报代价。

## 1. 环境
- 数据/回测用 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦）。
- >2min 任务后台跑 + `> 项目内日志 2>&1`，**不套 `| tail -n`**（管道读 EOF 才输出 ⇒ 像卡死）。

## 2. 时点 as_of（最易错）
- 「严格早于」≠「含当天」：用 `latest_completed_trading_day()`，不用 `prev_trading_day()`。
- `as_of` 四分支（`engine.pick.resolve_context`）：盘前=T-1+关叠加／竞价·盘中·未发布=今天+开叠加／16:30 后=今天+关／非交易日=最近已完成+关。`selftest._exec_path_checks` 锁死。
- 「本次产物」别靠文件名排序猜 ⇒ 解析 `engine.pick` stderr 的 `[pick] → <path>`。
- 当日行情为空 ≠ 无信号 ⇒ raise（退码 4）。脚本里 `20xxxxxx` 字面量先怀疑写死，日期一律 `resolve_trade_date()`。
- `DATA_PENDING_DATE` 必须被 `data_pending_note()` 读出来展示（本次是 T-1）。

## 3. 参数与口径（单一源 `config/v7.py`）
- 所有入口读 config；`quant_v7 doctor` 用 ast 比对 argparse 默认值，不一致退码 3。**改策略先改 config 再跑 `v7_review`。**
- 四闸门常量：`MARKET_AMT_MIN_YI=0`／`MARKET_MA=0`（实盘）／`MARKET_MA_BACKTEST=7`（回测口径）／`MIN_LIST_DAYS=0`。
  ★ 实测证明「实盘 0 与回测 7 不等价」：A(on+ma7) 108 笔/+770.52%／B(entry-off+ma7，=实盘真实) 118 笔/+910.96%、去前视 +557.41%／C(ma=0) 191 笔/−2.84%、回撤 77%。⇒ 值保持 0/7 不动；**卖点「大盘破 MA7 全清」绝不能关**。`_v7_param_source_checks` 锁死。
- ★★ **「加参数但消费方漏接」已复发 4 次**（`--max-mv` 空转／`as_command()` 漏 `--second-entry-days`／`v7_review` 手工拼参漏／今轮同型）。**从单一源取值 ≠ 消费全部键**；往 `as_backtest_args()` 加键必须同改 `as_command` 与 `v7_review`，否则 selftest 红。
- ★★ 代码段排除唯一源 `config.EXCLUDE_PREFIX` + `V7.is_excluded_code()`，现值 `("688","689","300","301","8","4","920")`。曾漏 301（回撤美化 7.4pp）、漏 920（6 笔北交所撑起 2025）。改后同跑两处调用方 + `_v7_universe_checks`。
- 主板 ST 涨跌幅 2026-07 由 ±5%→±10%（此前「pct>6% 结构性排 ST」只对 2026-06 前成立）；创业板 ST ±20%。
- PIT 名称表 `data/alt/name_pit.pkl`；回测 `--st-pit 1` 实测 0 笔变化。
- 竞价确认 `AUCTION_FILTER=0`（默认关，2026-12-05 进内核后 A/B 关 93/+3169.07 vs 开 91/+2308.77，仅 4 笔不同 ⇒ <1σ 不可分辨 + 原证据是事后剔除有缺陷）；`AUCTION_MAX_GAIN_PCT=0.5` 仅作对照开关，参数已进 `as_backtest_args`/`as_command`/`v7_review` 三消费方。
- 排序键唯一实现 `engine/v7_rank.py::rank_key()`（返回越大越好元组）；**insec 第二键 = 板块内当日涨幅「最弱」**（不是最强）：A/B 最弱 93/+3169 vs 最强 95/+2289。引用旧「insec +2.2pp」证据须注明是「选最弱」口径。

## 4. 选股漏斗
- 每天必产出（0 候选也出）：`reports/v7_funnel_<as_of>.json/.html` + 推送「## 漏斗」段；两种 mode `full`／`gate_blocked`（拦下就给 unevaluated，**不伪造链路**）；自校验「各层剔除和+存活==全库」否则退码 6。
- 正向口径：每层记 enter/passed/cut/pass_rate，条件写**保留条件**。
- 实证（20261202）：S18「今日上穿 MA7」437 只只过 6 只（1.4%）⇒ 0 候选主因是市场没突破，不是参数太严。
- 两套漏斗并存：`funnel_v7.py` 属 deepseek harness（无板块层、口径不同），只负责 WorkBuddy 侧。

## 5. 交付 / 自动化
- 唯一在线方案 = v7 自上而下；唯一入口 `scripts/quant_v7.py run`：守卫→增量刷新→`pick_v7 --types B --cache`→`exit_v7`→推送→留痕。
- 产物：`data/live/v7/pick_<as_of>_<HHMM>.json`、`data/live/daily_<date>.json`、`reports/exit_v7.json`、`reports/push/daily_*`、`reports/v7_funnel_*`、`logs/quant_v7.jsonl`、`data/live/paper_v7.json`。v7 快照**不得**写回 `data/live/pick_*.json` 根目录（旧工具会崩）。
- 仓位 `MAX_POS=1`＝单只满仓（不是 1/3）；`EXEC_STOP_LOSS=0`、无时间止损，卖点全交 6 条规则。
- 买点两条：`gain_since_low>=0` 必须在**策略层** `pick_v7`（删掉 +770→+298pp）；次日高开放弃线 `ABORT_OPEN_GAP_PCT=9.5`（推送印「开盘价≥XX.XX 则放弃」）。
- 卖点两入口、阈值单一源 `EXIT_*`：`exit_v7.py`（收盘权威）＋`check_sell_v7.py`（盘中巡检）。建新脚本前先 grep 现有实现。盘中巡检个股 MA7 用「前 7 日不含当日」（曾误用含当日，D4 已修）。
- 持仓台账唯一事实源 `v7_fills.jsonl`，`scripts/v7_reconcile.py` 推导持仓并对账 `v7_positions.json`；`quant_v7` 判卖点**前**对账，不一致退码 6 + 横幅（D5）。
- 定时任务两套别混：WorkBuddy 本机 3 个（08:05 run／08:25 守护／周五 16:00 review）；deepseek harness 侧（09:00 选股、10:30~14:30 sector_hourly、11:00/14:30 check_sell、21:00 quantbox_refresh）。对照表 `V7_PLAYBOOK.md` §4。
- 改模块后三件套：`selftest.py` + `smoke.py` + `gen_scripts_index.py --check`；改 `scripts/*.py` docstring 必须重跑索引器。
- 索引器 `DOC_FILES` 7 份（**刻意排除 CHANGELOG**，否则 `doc` 信号恒真）；判据「只收今天仍成立的文档」。仓库外有消费者的脚本（`screen_v7`/`export_panel_v7`/`feishu_*`）查不到引用，只能人工登记。

## 6. 产物卫生
- 派生看板必须从**当次** JSON 重生成（改文案/口径后先重写 JSON 再跑生成器）。
- 派生物带指纹 `datahub/freeze.py` + `.fingerprint`；跨日重写默认拒绝并记 `data/freeze/conflicts.jsonl`；拒绝后派生形态跟随**磁盘旧版**。
- ★ **输入为空禁止回退「内置样例」**（10-27 事故）⇒ fail-closed 到空。结论与选股矛盾先查分析层回退。

## 7. 基准与实证（全文 `RESEARCH.md`）
- 现行基准（`MIN_SEC_RET5=3.0`+`SECOND_ENTRY_DAYS=0`）：**end=20261127 = 90 笔/50.0%/+718.97%/31.44%**；**end=20261202 = 91 笔/50.5%/+803.52%/31.44%**（两个 end 差 1 笔/85pp，**引用必须带日期**）。
- 口径三条并列：① 文档基线 +770.52%（收盘卖、开仓闸门 on）；② 基线去前视 +523.46%；③ **实盘可得 +557.41%/回撤 37.94%**（entry-off 口径）。③ 才是对外说法。**+1494.47%（二次上车）已被证伪，禁止引用为预期**（`docs/SECOND_ENTRY_EVAL_20261203.md`）。
- **+770.52% 是历史区间上限值，不是预期收益**；v7 邻域 7 方向全往回走（去 gain≥0 +298、加 MA7>MA28 +99.8、放开创业板 +185.9…）⇒ 局部最优，改阈值先看 `STATUS.md` §四。
- 市值不是 alpha（800e8 五年从未生效，仅作风控）；共振/资金流已证伪（多概念同涨=追高指标）。
- 概念三用法：作**排序**=否决（rank=concept +228.20）｜作**门槛**可关掉（`CONCEPT_MODE=0` → +1313.39、MDD 29.66，但胜率 −1pp、优势集中 2025）｜作池子筛选=无效（ge30=top60=ge50 逐笔相同）。`turn50`/`bull30` 是前视。
- 角色分层：harness `--role` 三缺陷不可采纳；**正确形式=板块内当日涨幅排名**（胜率 52.7%、MDD 27.53、收益持平）。
- **滞后性是 alpha 而非缺陷**：买入距板块上穿 MA7 中位 7.5 日、板块位置 96.1% 分位；所有「更早」尝试全负（−209~−527pp）⇒ 「要涨时就发现」在日线做不到，需另建分钟级 PIT 链路。
- ★★ **回测内核在 `research/rebuild/topdown_v9.py`（不在 scripts 台账、不在 git）**，`COST = 0.0026` 是裸字面量、无 `--cost`、不在 config；而 `fees.py` 实算往返 **0.369%**（佣金0.017+印花0.05+滑点0.30+过户0.001）。2026-12-03 同策略 A/B：0.26 → **84 笔/+972.43%/MDD 15.51**；0.369 → **84 笔/+880.71%/16.12**（**−91.72pp**）。⇒ 报收益率用 0.369 口径；改 config 后基准会变（`TAIL30_MAX=0.5` 于 12-03 新增，文档尚未同步）。
- ★★ **2026-12-03 审计（对外口径改这一版）**：成本 0.26→0.369 ⇒ 972.43→880.71（−91.72pp）；卖点再改次日开盘（去同 bar 前视）⇒ **823.29 / MDD 19.75**。买入端无前视（`px=O[i+1,j]`，次日无开盘价直接放弃不回退）；数据自洽（377 万条主板记录 0 处 pct 不一致，含 197 只退市股，无生存偏差）。
- ★★ **「每年都涨」不是异常**：年度 z 仅 +0.85~+1.84（σ_year 33~47pp），「5 年全正」在无 alpha 下概率 **65.4%**。尾部：剔最赚 1/2/3/5/10 笔 → 641/474/346/182/**18.2%**；单笔中位仅 **+0.286%**。
- ★★ **突破形态本身零 alpha**：同日「上穿MA7+涨幅>6%+额≥5000万」股池内随机 +0.349% ≈ 全市场随机 +0.345%，策略 +3.30%（配对 t=2.82~2.96）⇒ alpha 全在**六层过滤+排序**，别在形态/涨幅阈值上做文章。
- ★★ **`RANK=insec` vs `sector` 不可分辨**：84 vs 82 笔、交集 73、仅 20 笔不同，累计 972 vs 1489.7（−517pp，2 笔主导）。**「insec 降 MDD 3.91pp」是错的**——那是 tail30 的功劳。保留 insec 的真实理由 = 中位 +0.286% vs −0.052%。
- **持仓画像（110 笔）**：均持 2.6 日、40.9% T+1 即卖、仓位占用仅 24.2% ⇒ 实际是「隔夜~2 日」超短，不是「数日至十余日」；空仓做逆回购是唯一确定为正的改进。
- 审计方法论：① 尾部依赖检验必须同档位比较；② **「多组结果逐笔完全相同」先怀疑改动没生效**；③ 报改进必须同时报差异笔数。
- 单次回测不可信（随机 selector σ13.8pp）⇒ `--seeds 20` 起步，<1σ 写「不可分辨」。30min/1min 粒度对买价与选股已证伪。跨 ETF 版本不可复现（`fetch_industry_etf.py` 用 now() 选代理 ETF，PIT 违规）。

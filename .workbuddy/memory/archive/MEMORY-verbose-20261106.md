
## 0. 2026-11-05 结构性变更（路径已变，旧笔记里的 artifacts/ 路径作废）
- **生产三阶段已迁**：`artifacts/panorama_{fetch,analyze,report}.py` → **`scripts/panorama/`**（入版本库）。
  运行数据从 `artifacts/panorama/` → **`data/panorama/`**（代码与数据分离）。
  ⇒ 任何写「`artifacts/panorama_*.py`」的旧记录/脚本路径都需改。
- **4 个回测前置工具已迁**：`build_fund_snap / fetch_margin / backfill_limit_detail /
  build_intraday_features` 从 `artifacts/` → `scripts/`。
- **策略常量单一源**：新增 `config/strategy.py`（TP=6.0 / STOP=12.0 / MAX_HOLD=120 /
  PLAN_PER_THEME=1 / MAX_POS=20 / ENV_POLICY）。`quant/screen/levels.py` 与 3 个
  `backtest_theme_*.py` 均改为引用。⚠ 那 3 个脚本的止损默认值由 6.0 对齐到 12.0，
  **未来重跑数字会与归档报告不同**；复现旧数字需 `--stop-mult 6.0`。
- **时点判定改了**：`latest_trade_date()` 15:00 后不再直接认为"今天已完成"，而是用
  `_daily_ready()` 探测 `daily(trade_date=)` 是否已发布（行数 >200）。未就绪 ⇒ 回退 T-1
  并置 `DATA_PENDING_DATE`。探测通道不可用（Mock/非 DataFrame）时沿用旧口径。
- **降级可见**：`daily_panorama` 的 `_DEGRADED` 会在 HTML 顶部打红横幅 + 推送首行标红。
- **台账三重保护**：`track_recommend._safe_write_state()` = 备份(留60份) + 只增校验 + 原子替换；
  `daily_guard.check_track_ledger()` 纳入体检。
- **playbook 梯队回退**：`ladder_<date>.json` 缺失时回退最近一期并标注滞后天数（不再直接 fail）。

# quant-dragon 项目记忆（长期·速查）

> 全文存档 → `.workbuddy/memory/archive/MEMORY-verbose-*.md`（最新 20261027）；研究 → `RESEARCH.md`；取证 → `FINDINGS.md`；流水 → `YYYY-MM-DD.md`。
> ★ 纪律不作门禁（不得以「已封存/基准日未推进/题材未绑定/阶段不符」拒产出）。四条底线：数字现算（取不到写「—」）；口径/时点/降级如实标注；合成数据不得冒充回测口径；换池换口径须报代价。

## 1. 运行环境
1. 数据/回测一律 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦）。
2. 长任务日志写项目内；>2 分钟走后台、**不要套 `| tail -n`**；`nohup &` 会随轮次回收。
3. 含反引号/代码片段的改写用 Edit/Write，别塞进 bash 双引号。

## 2. 技术事实与历史坑

**A 出入场/风控**
1. 题材不在启动/发酵期 → 不给买入推荐（现仅提示，不阻断）。
2. 可下单闸门 = **风险预算**（止损≤`MAX_RISK_PCT` ∧ 止盈≥`MIN_REWARD_PCT`），非盈亏比；`rr_ratio` 只展示。
3. 止损非默认风控，须先回测证明正增量；`stop_atr_mult=None` **回退 6×ATR**（≤0 才不设）；同类参数方向**随池变号**。
4. 「信号价」≠「可执行价」；`feasible` = 有效但**昂贵**（单笔有效、组合更差）⇒ 必须写代价。

**B 数据/接口**
5. 盘中 `daily/limit_list_d/kpl_list(今日)` 全 0 行 ⇒ 基准日取最近已完成交易日；`latest_trade_date()` 未收盘已回退。
6. ★ 本地资产：`marketx_*.pkl` 日线 9 字段×668 日×5300+ 只；`alt_*.pkl` 日度 10 字段。**只有日线、无 30 分钟**；线上侧仅 10~14 天 ⇒ 梯队结构无法历史复盘。`data/daily` 是按需缓存，非回测源。
7. MCP「已授权」≠ 业务可用 ⇒ 业务探针失败即判不可用。10-24 复核：可用 tushare/westock/tdx/ifind/dzh/alphapai/efunds/github；**pandadata 仍 200103**（`auth_status`/`list_methods` 正常，极易误判）；disabled caihui/agent-earth/wind-finance。`PandaDataAdapter`/`CaihuiAdapter` 已改 `ok=False` 并由 selftest 锁住。
8. `pro.news()` 不可回补（用 `major_news`）；`kpl_list`/`limit_list_d` 结算最慢且事后回填。
9. 回测 universe **无 PIT** ⇒ 绝对收益降级为相对结论；改 plan/缓存须同改指纹。
10. 成分快照必须带 `.vintage` sidecar（后缀不得以 `.json/.jsonl` 结尾）；陈旧 13 天虚高 3.54pp 并**翻转**结论。
11. 题材名→同花顺指数须**钉定+机器校验**（`theme_map.THS_VERIFIED`）：A 股目录/名相符/段位白名单 885,886→884→881→883→703→700/新鲜度，任一不过 ⇒ fail-closed。★ 精确同名跨市场更危险（曾把中国香港 871011.TI 当 A 股）。
12. 日期归一化 `_norm_ymd`→8 位：ISO 透传 `_freshness` 抛 `ValueError` 会**打断整链**；`pro.ths_daily(end_date=)` 只吃 8 位。`verify_themes(max_age_days=0)`+目标日=今天 ⇒ 必然全剔（正确）。
13. 「存在+可解析+字段齐」≠「内容有效」⇒ 内容闸门 `check_data.py --upstream-only`；存在性归 `daily_guard`/`check_freshness`，跨模块一致归 `smoke.py`。news 文件名 **ISO**、其余 8 位；`stages` 无文件属正常。
14. 报告数字现算；选输入不得用 `st_mtime`；排序不得依赖上游行序。

**★ 时点/as_of（最易错）**
15. **「严格早于」≠「含当天」**：`realtime.prev_trading_day()` 严格早于传入日；求「最近已完成交易日」必须用 **`latest_completed_trading_day()`**（含当天）。非交易日混用会**多退一天**（10-24 周六实测：应 20261023，给 20261022）。
16. **「本次产物」不能靠目录扫描猜**：`pick_<date>_<HHMM>.json` 按文件名排序**跨午夜失真** ⇒ 必须从 `engine.pick` **stderr 的 `[pick] → <path>` 行解析**；扫描只作 `--skip-pick` 回退。
17. **auction/intraday/closing 不得跑「当日涨停梯队」生成**（官方当日必空 ⇒ 心跳每天盘中都 ALERT）。`daily_panorama.should_skip_ladder()`：**只有 `as_of` 就是今天**才跳过（`closed` 16:30+ 不跳过=真告警）；★ 非交易日/盘前的 `as_of` 是过去某天、数据已发布 ⇒ 照跑重算。
18. **「当日行情为空」≠「无信号」**：`oversold_bounce.scan()` 空表必须 `raise`（退出码 4）。凡按日行情算信号处皆适用（官方 `daily` 17~20 点才齐）。
19. `as_of`/overlay 四分支（`engine.pick.resolve_context`）：**盘前=T-1+关叠加**（09:00 定时走这条）／**竞价·盘中·收盘后未发布=今天+开叠加**／**16:30 后=今天+关**／**非交易日=最近已完成（含当天）+关**。由 `selftest._exec_path_checks` 锁死（28 项）。

**Tushare 基本面坑（`artifacts/panorama_*.py`）**
20. `fina_indicator` 与 `income`/`cashflow` **更新不同步** ⇒ 比率用最新期、**绝对额退到最近齐全期并显式标注**。字段名：应收 `accounts_receiv`；**投资活动** `n_cashflow_inv_act`（筹资才是 `n_cash_flows_fnc_act`）。
21. `stk_holdertrade` **返重复行** ⇒ 按 `(ann_date, holder_name, change_vol, in_de)` 去重；`stk_surv` 不认 `start_date`。
22. `check_index_freshness` 收盘后仍可能 `ok=False` ⇒ CLI 直跑 0 推荐；变通 `pick.run(now=当日16:00)`。
23. ★ **单探针会误报**：`ths_daily` 按指数分批更新，撞上未更新指数即报「未更新」而**实际有票** ⇒ 须按题材实际用到的指数逐个判。
24. ★ **推荐数随数据完整度递增**（19:43 出 4 → 20:34 出 5 → 21:01 出 7）⇒ 收盘后**越晚越完整**，20:00 前会漏题材。

**C 确定性**
25. 抽样只用 `sampling.stable_sample()`；禁 `list(set)[:k]`。不得用未验证打分排序（实测负增量），`candidate_score` 只作标签。
26. sort key 并列须唯一 tiebreak（`ts_code`✅ / `id()`、`hash()`❌）；验收 `PYTHONHASHSEED=1` vs `999` 逐位一致。
27. 口径自洽校验 = `scripts/smoke.py`；测试日期动态取，比较须同源时钟。

**D 选股链路**
28. ★ **单一出口 `engine.pick`**：非交易日/盘前→最近完成交易日+官方；09:15–16:30→今日+**实时合成 bar**；16:30 后→今日+官方。交付 `reports/pick-latest.html`（+`pick-<date>.html`、`data/live/pick_<date>_<HHMM>.json`）并写 `reports/theme_pick_<date>.json`。**stdout 只许表格本体**。
29. ★ 盘中叠加层 `datahub/realtime.py`（唯一注入点）：腾讯 `qt.gtimg.cn` 合成未完成 bar，经 `rate_limit.set_override()` 注入 ⇒ `get_pro()` 不改。只兜底不覆盖；不进回测/不落盘；`amount_wan` 万元、`circ_mv_yi` 亿元、`vol` 手、[47]=涨停价。
30. ★ 题材阶段盘中换源：`ths_daily` 盘中全剔 ⇒ 用成分股实时涨跌等权合成当日 bar。**盘前 <09:15 不启用**（腾讯返昨收）。
31. ★ 消息链路：`theme_map.build_map`→`resolve_themes`（ladder ∪ 消息，**消息优先**）→`candidate.screen`（纯量价）→`levels`。消息只做题材发现，能否买走量价闸门；`strong_relax` 默认 False。
32. ★「每题材挂几只」是策略参数：默认 **1 只**、**低吸路径**；顺序须「先过入场过滤、再抽样」。回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**。
33. `--capital 0`（默认）= 不看本金 ⇒ `w_pct` 恒 0，并发判据在 `budget` 块。不要传 `--themes`，不要传 `--no-overlay`。
34. 「一股多题材」证据只够方向：275→358、单笔 +3.199→+4.657%、IS/OOS 同向；★ **代价 = 组合回撤 22.86→30.42%**。
35. 题材池线上/回测**不同源**；54 点扫描无配置越过 z≥1 ⇒ 维持默认。盘中 `ladder_<today>.json` 缺失 ⇒ 回退最近一期并写明「落后 N 天」。

**E 产物冻结/卫生**
36. 派生物须带**口径指纹**（含全部会改内容的开关）；命中要**比指纹**；口径变更须**重跑全部比较对象**。回测/线上共用常量须同源。
37. 已交付派生物不许被静默改写：`datahub/freeze.py` + sidecar `<artifact>.fingerprint`；跨日重写默认**拒绝留旧** + 记 `data/freeze/conflicts.jsonl`。sidecar 后缀**绝不能**以 `.json/.jsonl` 结尾；`--force-refreeze` 只修**从未交付**的坏产物。
38. 两种冻结：`frozen_write_json`（整文件哈希）vs `frozen_write_jsonl_locked`（**按主键分片**）。无 `closed` 行不落键；`facts` 不在主键里会静默失效 ⇒ 抛 `ValueError`。`date_of()` 取**最后一个 8 位数字组**。静态/冻结件**不得嵌会随运行增长的计数**。
39. ★ `oversold_bounce` 台账主键 `(date, ts_code)`：`scan_and_write` 与 `settle` **两处都要**传复合键。
40. 删产物前查引用（`grep -rl` + README）；`reports/theme_pick_*.json`/`playbook_*.json` 连 `.fingerprint` **一律不得删**。清理只动「`.gitignore` 覆盖 + 可重建」的派生物（`scripts/prune_cache.py` 默认 dry-run）。★ 禁删件多在 `data/backtest/cache/` ⇒ 核对须 `find data -name`。
41. 仓库根不放可执行脚本；不写「就地补丁脚本」。改过分类器/筛选器后 `data/stages/`、`reports/`、`data/live/` 必须**重跑**。
42. ★ **改注释也可能改派生物**：`scripts/README.md` 收录每个脚本的**模块 docstring** ⇒ 增删 `scripts/*.py` 模块 docstring 后必须重跑 `gen_scripts_index.py`（函数级不影响）。
43. ★★ **冻结拒绝后所有派生形态必须跟随磁盘版本**：`build_playbook` JSON 被 `refused` 时 HTML 必须用**磁盘旧 JSON** 渲染（读不回则跳过 HTML）；否则同一交付件两形态给出不同数字。
44. ★★ **重算优先于历史封存**（用户 10-24 口径「就是要重算，用最新的舆情和行情」）：`engine.pick` 对 `theme_pick_<date>.json` 用 `force=True`，盘前 as_of=T-1 会**有意重算覆写**。三条保障：① 原文留档 `data/live/pick_<date>_<HHMM>.json`；② 盘前合并「今天」舆情（`needs_today_news`）；③ 打印 `↻`。⚠ as_of 必须正确（见 15）：10-24 00:05 因 as_of 错退一天，把 10-22 两份产物覆写成重算版、**永久丢失**。

**F 闸门/运维**
45. `--date` 不硬编码；出报告前过新鲜度门（`resolve_trade_date()`，⚠ 返回**元组**）。修法顺序 `limit_up.engine`→`pick`→`build_playbook`。
46. `daily_guard.py`（`--begin`/`--step`/`--check`）；软依赖失败记 `skip`。★ **登记与 `--check` 必须严格串行**（并行会误报漏跑并写脏 `ALERTS.md`）。
47. ★★★ 心跳已内联进 `daily_panorama`（`_hb_begin/_hb/_hb_check`，`REQUIRED_STEPS=("pick","fetch","analyze","report")`）；看门狗已删。`daily_guard.py` 本体保留（`sample_progress()` 被 import）。
48. 闸门三必查：输入范围（`SKIP_DIRS` 漏 `artifacts/` ⇒ 假红）、可证伪、封条有无读取方。「缺失 vs 取 0」一律 **`is None`**。环境/基准判据缺数据 fail-closed（`ENV_STALE_MAX_DAYS=15`）；日历窗口起点不得硬编码年份。
49. 机械生成物须接入闸门；改代码/写完 `reports/` 后都要重跑 `gen_scripts_index.py --check` 与 `selftest`。
50. 运维：区分来源、断言限范围、降级留痕（`freeze.py` 记 `origin`）；兜底不得只 `pass`。「有无某参数」走 **AST**（grep 断言行不可靠）；CSS 判据须同时命中 `.cls{` 与 `.cls{{`。
51. OOS 检验「持有期」时 OOS 窗口须 ≥ 持有期；协议 A 只由 `--is-days` 决定 ⇒ 跨产物相同，不得横向比较。
52. 「优化」必须交代代价；偏离默认值须先回测证明正增量（几何 `6.0/12.0/120` 是定稿值）。**策略冻结期已于 2026-10-13 取消**（≠取消取证）。
53. 巡检常见误报：① 0 字节=`__init__.py` ② `ALERTS.md` 按需生成 ③ README「待办」=计划非死链 ④ 裸 import 的 `config`/`engine` 是 PEP 420 命名空间包 ⑤ 裸 `except:` 全在注释/HTML。★ 遗留：README **P1-1 策略失效监控**仍无（分年 +67.76%→+37.48%→+7.54%）。
54. ★★★ **输入为空时禁止回退到「内置样例」**（10-27 事故）：`panorama_analyze` 在 picks=0 时回退硬编码 7 只旧名单+旧买区，报告模板又写死「收盘后·官方口径」「4 只中 1 只亏损」⇒ 结论段与「可下单 0 只」**自相矛盾**（打出「首选 瑞芯微」，数字全是 10-22 快照）。凡兜底一律 fail-closed 到空；口径文案读 `context.json.moment`（字段是 `ladder_stale_days` 不是 `ladder_lag_days`），禁止硬编码。**判据：结论与选股矛盾 ⇒ 先查分析层回退，别怀疑选股**。已由 selftest 4 条锁住。

**G/H 实证结论** —— 全文见 `RESEARCH.md`：
- 30 分钟/1 分钟粒度对买入价/选股已证伪，**不要再试**；「收盘价站住买区」= 日线 `close` 等价。报穿透率必须**连着池报**；卖出端跳空是稳定净正贡献。
- PIT 成分拿不到（`ths_member` 只有当前）；前视偏差上界题材层 ≈ +31pp。四硬条件是**排除法**，结论须叠加质量描述。
- ★★ **单次回测数字不可信**：随机 selector 20 盐化 +4.9%~+54.4%、σ 13.8pp ⇒ 比较必须 `--seeds 20` 起步，<1σ 写「不可分辨」。确定性 selector（`small`/`chips`）无实现分布。
- ★★★ **标签/几何口径决定一切**：正确标签 = `y = 1[挂单成交] × 反弹至止盈`；「ATR 压小止盈」已证伪 ⇒ 凡「因子无效」先怀疑标签。
- ★★ **线上口径**：`STOP_ATR_MULT=12.0`（灾难刹车，`MAX_RISK_PCT=75`）、`SELECT_MODE=SELECTOR_SMALL`。胜率须带段：`small` IS 74.0% / OOS 58.7%（OOS 组合 −1.89%）/ 全窗口 70.9%（含前视）。
- ★★「配置生效了」≠「链路接通了」⇒ 切 selector 须断言源码含全部特征键。
**I 2026-10-23 新增（全文见 README §23 / 流水 2026-10-23.md）**
- 题材映射 DOMAIN_MAP 10→**130 领域/128 题材**，四判据机器校验、触发词零重复；未命中独指数的别名归父（HBM→存储、碳化硅→第三代、覆铜板→PCB）。
- **全面利好**：`_is_policy_positive` 增「行业景气」通道（研报上调+涨价/中标/订单/预增/量产…），**必须命中题材词**才放行、只作弱驱动，须在「预期过滤」之前判。
- LLM 兜底+交叉验证、外盘隔夜信号（纳指跌>2%→低开 91%；A50 已拉到却没参与判定）、盘中 `live_theme_ladder()` 贪心去重 —— 均只提示不改买区。★ 用户方法论：一股多题材≠所有标签激活，看「行情激活的那个标签」，用涨停梯队（排除垃圾股）而非板块整体涨幅。

## 3. 交付约定
- ★★ **自动化唯一入口 = `scripts/daily_panorama.py`**（梯队+快照→选股→计划书→取数→分析→报告→结论，约 40~90s；**不要手工抄 PICK 字典**，基准日取 pick 的 `as_of`）。
- ★ **盘中同一套流程**：`apply_intraday()` 用腾讯快照合成 bar；**PE/PB/PS 按价格比例推算**、**市值/换手/量比用快照实时值**；报告必打「⚠ 本次为盘中口径」。盘中 MA20 含未完成 bar 会漂移。
- ★★ **个股推荐唯一展示形式（2026-10-26 定稿）= `scripts/pick_table.py` 的「个股推荐总表」**，不得拆多张表。13 列固定顺序：标的／题材(同时属)／来源·确认路径／舆情推导(条/强·标签)／梯队信息／阶段／现价／买区／四条判据（**列名写含义、不用 ABCD**）／权重（+表尾「四条件通过数」）。已内联进 `daily_panorama.print_conclusion`（渲染失败只降级）。
  坑：① `by_theme` 里**同时含梯队题材**（news_count=0）⇒ 判来源必须看 `source` 前缀；② `buy_recommendations.theme` 跨题材时是合并串，主题材须以 `orders.theme` 为准，否则「同时属」标反。
- ★★ 默认交付件 = `reports/pick-latest.html`；`playbook-<date>.html` 是同口径渲染，**不是第二套推荐**。推送口径 = `engine.pick` stdout 原样（`MD_COLS` 锁列）。
- ⚠ `latest_pick_json()` 按**文件名字典序**取最后一个 ⇒ 可能读**上一轮** JSON（判据：比对 `buy_recommendations` + `orders.rows`）。
- 其它报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，须带「已知局限」+「不构成投资建议」footer。实盘台账只读聚合；计划书带「交付件溯源」块。
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py`+`smoke.py`+`gen_scripts_index.py --check`。
- ★★ 定时任务实况（2026-11-05 核对，**勿再凭记忆回答**）：
  · `8c7c5b5e` **主系统盘前选股：每工作日 08:05** 触发（跑 `daily_panorama.py`），抖动后约 08:20~08:25 出结果
  · `7466e09a` 盘前补跑守护：08:25 检查，未出结果则补跑
  · **其余定时任务已于 2026-11-05 全部删除**（v4 16:30、自迭代 22:30）——只保留主系统与守护两条
  ⚠ 曾有旧记录写「主流水线 e4f5a7e4 · 每交易日 09:00」，**该条已过时**，09:00 是错的。

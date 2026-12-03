# quant-dragon 项目记忆（长期·速查）

> 全文存档 → `archive/MEMORY-verbose-*.md`（最新 20261022）；研究 → `RESEARCH.md`；取证 → `FINDINGS.md`；流水 → `YYYY-MM-DD.md`。
> ★ 原 44 条纪律**已取消作门禁**（不得以「已封存/基准日未推进/题材未绑定/阶段不符」拒产出）。保留四条：① 数字现算，取不到写「—」；② 口径/时点/降级如实标注；③ 合成数据不得冒充回测口径；④ 换池换口径须报代价。

## 1. 运行环境
1. 数据/回测一律 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦）。
2. 长任务日志写项目内；>2 分钟走后台、**不要套 `| tail -n`**；`nohup &` 会随轮次回收。
3. 非托管 bash 可用（coreutils 已修）；含反引号/代码片段的改写用 Edit/Write，**别塞进 bash 双引号**。

## 2. 技术事实与历史坑

**A 出入场/风控**
1. 题材不在启动/发酵期 → 不给买入推荐（现仅提示，不阻断）。
2. 可下单闸门 = **风险预算**（止损≤`MAX_RISK_PCT` ∧ 止盈≥`MIN_REWARD_PCT`），非盈亏比；`rr_ratio` 只展示。
3. 止损非默认风控，须先回测证明正增量。`stop_atr_mult=None` **回退 6×ATR**（≤0 才不设）。同类参数方向**随池变号**。
4. 「信号价」≠「可执行价」：含形态确认取确认完成时点价。
5. `feasible` = 有效但**昂贵**（单笔有效、**组合更差**）⇒ 必须写代价。

**B 数据/接口**
6. 盘中 `daily/limit_list_d/kpl_list(今日)` 全 0 行 ⇒ 基准日取最近已完成交易日；`latest_trade_date()` 未收盘已回退。
6a. ★ **本地数据资产**：`marketx_*.pkl` 日线 9 字段 × **668 日**（20240102~20261009）× 5,300+ 只；`alt_*.pkl` 日度 10 字段。**只有日线，无 30 分钟**。**线上侧只有 10~14 天** ⇒ **梯队结构无法历史复盘**。`data/daily` 是按需缓存，**不是回测源**。
7. MCP「已授权」≠ 业务可用（PandaData `ok:true` 却返 `200103`）⇒ 业务探针失败即判不可用。
7a. ★ 2026-10-24 全量复核（逐个真实只读调用）：**可用** = tushare / westock / tdx / ifind / dzh / alphapai / efunds / github；**pandadata 仍 200103**（套餐无数据权限，`auth_status` 与 `list_methods` 都正常，故极易误判）；**disabled** = caihui / agent-earth / wind-finance。已把 `PandaDataAdapter` 的 concept/lhb、`CaihuiAdapter` 全部三条改为 `ok=False`（原为 True ⇒ 体检假绿），并由 `selftest._connector_probe_truth_checks` 锁住。**探针的 ok 必须代表"此刻能拿到数据"，不是"曾经拿到过"。**
8. `pro.news()` 不可回补（用 `major_news`）；`kpl_list` 结算最慢且事后回填，`limit_list_d` 亦回填。
9. 回测 universe **无 PIT** ⇒ 绝对收益降级为相对结论；改 plan/缓存须同改指纹。
10. 成分快照必须带 `.vintage` sidecar（后缀不得以 `.json/.jsonl` 结尾）；陈旧 13 天虚高 3.54pp 并**翻转**结论。
11. 题材名→同花顺指数须**钉定+机器校验**（`theme_map.THS_VERIFIED`）：A 股目录/名相符/段位白名单 885,886→884→881→883→703→700/新鲜度，任一不过 ⇒ fail-closed。★ 精确同名跨市场更危险（曾把中国香港 871011.TI 当 A 股）。
12. 日期归一化 `_norm_ymd`→8 位：ISO 透传 `_freshness` 抛 `ValueError` 会**打断整链**；`pro.ths_daily(end_date=)` 只吃 8 位。
13. `verify_themes(max_age_days=0)` + 目标日=今天 ⇒ **必然全剔**，这是正确行为。
14. 「存在+可解析+字段齐」≠「内容有效」⇒ 内容闸门 `check_data.py --upstream-only`；存在性归 `daily_guard`/`check_freshness`，跨模块一致归 `smoke.py`。news 文件名 **ISO**、其余 8 位；`stages` 无文件属正常。
15. 报告数字现算；选输入不得用 `st_mtime`；排序不得依赖上游行序。
15g. ★★ **「严格早于」≠「含当天」**：`realtime.prev_trading_day()` 严格早于传入日；求「最近已完成交易日」必须用 **`latest_completed_trading_day()`**（含当天）。非交易日（周末/节假日）混用会**多退一天**（2026-10-24 周六实测：应 20261023，`prev` 给 20261022）。`engine.pick.resolve_context()` 非交易日分支即此坑。
15h. ★★ **「本次产物」不能靠目录扫描猜**：`data/live/pick_<date>_<HHMM>.json` 按文件名排序**跨午夜失真**（次日 `_0005` 排在前一天 `_2053` 之前）⇒ 必须从 `engine.pick` **stderr 的 `[pick] → <path>` 行解析**；目录扫描只作 `--skip-pick` 回退。2026-10-24 实测：表格读 10-23、挂单池算 10-22，表面完全看不出来。
15i. ★★ **auction/intraday/closing 不得跑「当日涨停梯队」生成**：官方 `limit_list_d` 当日必空 ⇒ `limit_up.engine` 返回 3 ⇒ 心跳**每天盘中都 ALERT**（把红当常态）。由 `daily_panorama.should_skip_ladder(moment, explicit_date, as_of, today)` 判：**只有 `as_of` 就是今天**才跳过（`closed`(16:30+) 不跳过 —— 那是真告警）；★ 非交易日/盘前的 `as_of` 是过去某天、数据早已发布 ⇒ **照跑重算**（2026-10-25 周日 16:21 实测：只看钟点会把周末误判成 closing 而跳过）。
15j. ★ **「当日行情为空」≠「无信号」**：`oversold_bounce.scan()` 空表必须 `raise`（退出码 4），不得返回 `[]` 冒充「今天没机会」。凡按日行情算信号的地方都适用（官方 `daily` 17~20 点才齐）。
15k. ★ 完整系统的 `as_of`/`overlay` 四分支（`engine.pick.resolve_context`）：**盘前=T-1+关叠加**（定时任务 09:00 走这条）／**竞价·盘中·收盘后未发布=今天+开叠加**／**16:30 后=今天+关**／**非交易日=最近已完成（含当天）+关**。已由 `selftest._exec_path_checks` 锁死（28 项）。

*Tushare 基本面坑（`artifacts/panorama_*.py`）*
15a. `fina_indicator` 与 `income`/`cashflow` **更新不同步** ⇒ 比率用最新期、**绝对额退到最近齐全期并显式标注**，不得把中报数字挂三季报标题。
15b. 字段名易错：资产负债表应收 = `accounts_receiv`；现金流量表**投资活动** = `n_cashflow_inv_act`（**筹资**才是 `n_cash_flows_fnc_act`）。
15c. `stk_holdertrade` **返重复行** ⇒ 按 `(ann_date, holder_name, change_vol, in_de)` 去重；`stk_surv` 不认 `start_date`。
15d. `check_index_freshness` 收盘后仍可能 `ok=False` ⇒ CLI 直跑 0 推荐；变通 `pick.run(now=当日16:00)`。
15e. ★★ **单探针会误报**：`ths_daily` **按指数分批更新**，撞上未更新指数即报「未更新」而**实际有票** ⇒ 判可用性须按题材实际用到的指数逐个判。
15f. ★ **推荐数随数据完整度递增**（19:43 出 4 → 20:34 出 5 → 21:01 出 7）⇒ 收盘后**越晚跑越完整**，20:00 前会漏题材。

**C 确定性**
16. 抽样只用 `sampling.stable_sample()`；禁 `list(set)[:k]`。不得用未验证打分排序（实测**负增量**），`candidate_score` 只作标签。
17. sort key 并列须唯一 tiebreak（`ts_code`✅ / `id()`、`hash()`❌）；验收 `PYTHONHASHSEED=1` vs `999` 逐位一致。
18. 口径自洽校验 = `scripts/smoke.py`（端到端断言 + 离线重算 `build_orders` 逐位比对）。
19. 测试日期动态取，与 `datetime.now()` 比较须同源时钟。

**D 选股链路**
20. ★ **单一出口 `engine.pick`**：非交易日/盘前→最近完成交易日+官方；09:15–16:30→今日+**实时合成 bar**；16:30 后→今日+官方。交付 `reports/pick-latest.html`（+`pick-<date>.html`、`data/live/pick_<date>_<HHMM>.json`）并写 `reports/theme_pick_<date>.json`。**stdout 只许表格本体**。
21. ★ 盘中叠加层 `datahub/realtime.py`（唯一注入点）：腾讯 `qt.gtimg.cn` 合成未完成 bar，经 `rate_limit.set_override()` 注入 ⇒ `get_pro()` 不改。只兜底不覆盖；不进回测/不落盘；`amount_wan` **万元**（2026-10-23 实测更正，非千元）、`circ_mv_yi` 亿元、`vol` 手、[47]=涨停价。
22. ★ 题材阶段盘中换源：`ths_daily` 盘中全剔 ⇒ 用成分股实时涨跌等权合成当日 bar。**盘前 <09:15 不启用**（腾讯返昨收）。
23. ★ 消息链路：`theme_map.build_map`→`resolve_themes`（ladder ∪ 消息，**消息优先**）→`candidate.screen`（纯量价）→`levels`。消息只做题材发现，能否买走量价闸门；`strong_relax` 默认 False。
24. ★「每题材挂几只」是策略参数：默认 **1 只**、**低吸路径**；顺序须「先过入场过滤、再抽样」。回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**。
25. `--capital 0`（默认）= 不看本金 ⇒ `w_pct` 恒 0，并发判据在 `budget` 块。不要传 `--themes`，不要传 `--no-overlay`。
26. 「一股多题材」已落地，证据只够方向：275→358、单笔 +3.199→+4.657%、IS/OOS 同向；★ **代价 = 组合回撤 22.86→30.42%**。
27. 题材池线上/回测**不同源**（回测：`type=='N'` ∧ 段位∈{885,886,881,884} ∧ `count∈[20,200]` ∧ 前 40）；54 点扫描无配置越过 z≥1 ⇒ 维持默认。盘中 `ladder_<today>.json` 缺失 ⇒ 回退最近一期并写明「落后 N 天」。

**E 产物冻结/卫生**
28. 派生物须带**口径指纹**（含全部会改内容的开关）；命中要**比指纹**；口径变更须**重跑全部比较对象**。回测/线上共用常量须同源。
29. 已交付派生物不许被静默改写：`datahub/freeze.py` + sidecar `<artifact>.fingerprint`；跨日重写默认**拒绝留旧** + 记 `data/freeze/conflicts.jsonl`。sidecar 后缀**绝不能**以 `.json/.jsonl` 结尾；`--force-refreeze` 只修**从未交付**的坏产物。
30. 两种冻结：`frozen_write_json`（整文件哈希）vs `frozen_write_jsonl_locked`（**按主键分片**）。无 `closed` 行不落键；`facts` 不在主键里会静默失效 ⇒ 抛 `ValueError`。`date_of()` 取**最后一个 8 位数字组**。静态/冻结件**不得嵌会随运行增长的计数**。
30a. ★ `oversold_bounce` 台账主键是 `(date, ts_code)`：`scan_and_write` 与 `settle` **两处都要**传复合键（2026-10-23 只修 settle，scan 仍 `key="date"` ⇒ `ValueError`，台账**完全写不进**；2026-10-24 修）。
31. 删产物前查引用（`grep -rl` + README）；`reports/theme_pick_*.json`/`playbook_*.json` 连同 `.fingerprint` **一律不得删**。清理只动「`.gitignore` 覆盖 + 可重建」的派生物（`scripts/prune_cache.py` 默认 dry-run）。★ **禁删件多在 `data/backtest/cache/`** ⇒ 核对必须 `find data -name`。
32. 仓库根不放可执行脚本；不写「就地补丁脚本」。改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。
32a. ★ **改注释也可能改派生物**：`scripts/README.md`（活性清单）表格收录每个脚本的**模块 docstring**⇒ 给任何 `scripts/*.py` 增删模块 docstring 后必须重跑 `gen_scripts_index.py`，否则 `daily_guard` 判据 E 报「清单陈旧」。（函数级 docstring 不影响。）
32b. ★★ **冻结拒绝之后，所有派生形态必须跟随磁盘版本**：`build_playbook` 的 JSON 被 `refused` 时，HTML 必须用**磁盘旧 JSON** 渲染（读不回来则跳过 HTML）；否则出现「JSON 停在旧时间、HTML 是新数据」的不同源——同一交付件的两个形态给出不同数字，比「没更新」更危险（2026-10-24 实测）。
32c. ★★ **重算优先于历史封存（用户 2026-10-24 明确口径：「就是要重算，用最新的舆情和行情」）**：`engine.pick` 对 `theme_pick_<date>.json` 用 `force=True`，盘前 as_of=T-1 会**有意重算并覆写**该日产物（实测 20261020 重算 5 次、全库 forced 17 次）——这是要的行为：同一交易日 20:53 与次日凌晨结果**确实不同**（涨停 64→82 只，`limit_list_d` 夜间回填）。三条保障：① 每次运行原文留档 `data/live/pick_<date>_<HHMM>.json`（不可变）；② 盘前额外合并「今天」舆情（`engine.pick.needs_today_news`，与 `ensure_today_news` 的「非当日不抓」不矛盾）；③ 打印 `↻` 说明日志。⚠ 但 as_of 必须正确（见 15g）：10-24 00:05 因 as_of 错退一天，把 10-22 两份产物覆写成重算版，**未入 git 永久丢失**。

**F 闸门/运维**
33. `--date` 不硬编码；出报告前过新鲜度门（`resolve_trade_date()`，⚠ 返回**元组**）。修法顺序 `limit_up.engine`→`pick`→`build_playbook`。
34. `daily_guard.py`（`--begin`/`--step`/`--check`）；软依赖失败记 `skip`。★ **登记与 `--check` 必须严格串行**（并行会误报漏跑并写脏 `ALERTS.md`）。Agent Mail 邮箱**未开通** ⇒ 回复即告警通道。
34a. ★★★ **心跳脱节已修复（2026-10-23）**：原「09:00 自动化只跑 daily_panorama、其 run_step 不登记心跳」⇒ 已内联 `_hb_begin/_hb/_hb_check` 进 daily_panorama，`REQUIRED_STEPS = ("pick","fetch","analyze","report")`。看门狗自动化 `6cd65db2` 已删（备份 `memory/automations/deleted-6cd65db2-20261022.md`）。`daily_guard.py` 本体未删（`sample_progress()` 被 `build_sample_ledger.py` import）。
35. 闸门三必查：输入范围（`SKIP_DIRS` 漏 `artifacts/` ⇒ 假红）、可证伪、封条有无读取方。「缺失 vs 取 0」一律 **`is None`**，不得 `x or 默认值`。
36. 环境/基准判据缺数据必须 fail-closed（`env_missing` + `ENV_STALE_MAX_DAYS=15`）；`gate.checks` 条目数变化即判据集变了。交易日历窗口起点不得硬编码年份。
37. 机械生成物须接入必跑闸门；改代码后重跑 `gen_scripts_index.py`（`--check` 已并入 `daily_guard` 判据 E）；**写完 `reports/` 也要重跑**，否则 selftest 假红。
38. 运维：区分来源、断言限范围、降级留痕（`freeze.py` 记 `origin`）；`selftest` 禁令只锁代码；兜底不得只 `pass`；闸门**接得进哪里**比有没有更关键。
39. `grep` 断言行不可靠 ⇒「有无某参数」走 **AST**；报告须记录被推翻的怀疑。复用共享 CSS 类名写错 = 静默无样式（判据须同时命中 `.cls{` 与 `.cls{{`）。
40. OOS 检验「持有期」时 OOS 窗口须 ≥ 持有期；协议 A 只由 `--is-days` 决定 ⇒ 跨产物相同，不得横向比较。
41. 「优化」必须交代代价；偏离默认值须先回测证明正增量（几何 `6.0/12.0/120` 是定稿值）。**策略冻结期已于 2026-10-13 取消**（取消冻结 ≠ 取消取证）。
42. 巡检常见误报：① 0 字节 = `__init__.py` ② `ALERTS.md` 按需生成 ③ README「待办」= 计划非死链 ④ 裸 import 的 `config`/`engine` 是 PEP 420 命名空间包 ⑤ 裸 `except:` 全在注释/HTML。★ 遗留：README **P1-1 策略失效监控**仍无（分年 +67.76%→+37.48%→+7.54%）。

**G 实证结论** —— 全文迁 `RESEARCH.md §G2`，日常只需记 4 条：
- 30 分钟/1 分钟粒度对买入价/选股已证伪，**不要再试**；「收盘价站住买区」= 日线 `close` 等价（44/45）。
- 报穿透率必须**连着池报**；卖出端跳空是稳定净正贡献（43）。
- PIT 成分拿不到（`ths_member` 只有当前），方案 A 已作废（55）；前视偏差上界题材层 ≈ +31pp（56）。
- 四硬条件是**排除法**，给结论必须叠加质量描述（ROE 下限/负债率/扭亏 vs 真增长）（45a）。

**H 选股与评估口径** —— ★ 全文见 `RESEARCH.md`，日常只需记住 5 条：
- ★★ **单次回测数字不可信**：20 盐化实现 +4.9%~+54.4%、σ 13.8pp ⇒ 比较必须 `--seeds 20` 起步，<1σ 写「不可分辨」。（⚠ 该分布只适用于**随机** selector；`small`/`chips` 等确定性 selector 无实现分布，`--seeds` 会被忽略。）
- ★★★ **标签/几何口径决定一切**：正确标签 = `y = 1[挂单成交] × 反弹至止盈`；「ATR 压小止盈」已证伪 ⇒ 凡「因子无效」先怀疑标签。
- ★★ **线上口径**：`STOP_ATR_MULT = 12.0`（灾难刹车，`MAX_RISK_PCT=75`）；`SELECT_MODE = SELECTOR_SMALL`。
- ★★ **引用胜率必须带段**：`small` IS 74.0% / OOS 58.7%（OOS 组合 **−1.89%** 仍亏）/ 全窗口 70.9%（含前视）。
- ★★ **「配置生效了」≠「链路接通了」** ⇒ 切 selector 须断言源码含全部特征键，否则静默退回随机。

**I 2026-10-23 新功能（详见 README §23 + 流水 2026-10-23.md）**
- 数据新鲜度修复：daily_panorama 内嵌补回 ⓪梯队+快照+①½计划书（10-22 一体化改造漏掉的 4 步已全补齐，smoke 恢复 32/32）。
- 题材映射 DOMAIN_MAP 10→**130 领域/128 题材**（四批：政策 + 算力硬件/AI + 新能源/军工 + 消费/金融/基建/医药/金属/化工等），均经 `find_ths_index`+四判据机器校验，触发词零重复；未命中独指数的别名归父（HBM→存储、碳化硅→第三代、覆铜板→PCB、鸡肉→生猪养殖、智能驾驶→无人驾驶、折叠屏→柔性屏等）。
- **全面利好信号**：`_is_policy_positive` 新增「行业景气」通道（券商研报上调 + 涨价/提价/中标/订单/业绩预增/技术突破/量产/放量…），**必须命中题材词**才放行、只作弱驱动（strong=False）；★ 修正 `_FOREIGN_SUBJECTS`（移除投行、保留央行）；行业景气判断放在「预期过滤」之前（避免「券商上调**预期**」被误伤）。★ 光通信盲区由此修补（中际旭创/新易盛公告 → CPO 题材）。
- LLM 兜底+交叉验证（**默认开启**）：`quant/news/llm_judge.py`（OpenAI 兼容/DeepSeek，key 走 `~/.llm_api_key`+`~/.llm_model`）；兜底→`llm_discovered`、交叉验证→`llm_crosscheck`，均只展示不进闸门；`llm_cache` 跨日去重省 token；逆回购/MLF 常规操作过滤（`_routine_omo`）。
- 外盘信号 `quant/news/overnight_global.py`：纳指隔夜跌>2%→A股低开概率 91%（954 日验证，r=0.196），只提示不改买区。
- 盘中近似题材梯队 `engine.pick.live_theme_ladder()`：实时涨停+40池+26题材，**贪心去重**（每涨停股只归「行情激活」的最强题材），龙头/梯队/中军（复用 zhongjun.py）。落盘 `live_theme_ladder` 进推送。★ 用户方法论：一股多题材≠所有标签都激活，关注「行情激活的那个标签」，用涨停梯队（排除垃圾股）而非板块整体涨幅。

## 3. 交付约定
- ★★ **09:00 自动化唯一入口 = `scripts/daily_panorama.py`**：⓪梯队+快照 → ①选股(engine.pick，LLM兜底默认开) → ①½计划书(build_playbook) → ②取数 → ③分析 → ④报告 → ⑤结论，约 80s。**不要手工抄 PICK 字典**；基准日取 pick 的 `as_of`（盘前 ≠ today）。
- ★ **盘中同一套流程**：Tushare 日频盘中**无当日数据** ⇒ `apply_intraday()` 用腾讯快照合成 bar；**PE/PB/PS 用价格比例推算**，**市值/换手/量比用快照实时值**；报告必打「⚠ 本次为盘中口径」。盘中 MA20 含未完成 bar 会漂移。
- ★★ 默认交付件 = `reports/pick-latest.html`；`playbook-<date>.html` 是同口径执行渲染，**不是第二套推荐**。推送口径 = `engine.pick` stdout 原样粘贴（列名/列序由 `MD_COLS` 锁死）。
- ⚠ `daily_panorama.latest_pick_json()` 按**文件名字典序**取最后一个 ⇒ 盘前 09:06 跑会选中**昨日 21:17** 的 JSON 而非本次 `_0906`（同基准日官方口径、实测逐字段一致无害；两轮口径不同时会读旧轮）。判据：比对 `buy_recommendations` + `action.orders.rows`。
- 其它报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，须带「已知局限」+「不构成投资建议」footer。实盘台账只读聚合；计划书带「交付件溯源」块。
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py` + `smoke.py` + `gen_scripts_index.py --check`。
- ★ 定时任务：**仅剩 1 条** —— 主流水线 `e4f5a7e4`（每交易日 09:00）。心跳看门狗已于 2026-10-22 删除（见 §2-F/34a）。

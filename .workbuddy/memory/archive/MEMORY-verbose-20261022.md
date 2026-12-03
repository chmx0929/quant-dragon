# quant-dragon 项目记忆（长期·速查）

> 全文 → `archive/MEMORY-verbose-20261021.md`；研究 → `RESEARCH.md`；取证 → `FINDINGS.md`；流水 → `YYYY-MM-DD.md`。
> ★ 原 44 条纪律**已取消作门禁**（不得以「已封存/基准日未推进/题材未绑定/阶段不符」拒产出）。保留：① 数字现算，取不到写「—」；② 口径/时点/降级如实标注；③ 合成数据不得冒充回测口径；④ 换池换口径须报代价。

## 1. 运行环境
1. 数据/回测必须 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦）。
2. 长任务日志写项目内；>2 分钟走后台、**不套 `| tail -n`**；`nohup &` 被轮次回收。

## 2. 技术事实与历史坑

**A 出入场/风控**
1. 题材不在启动/发酵期 → 不给买入推荐（现仅提示，不阻断）。
2. 可下单闸门 = **风险预算**（止损≤`MAX_RISK_PCT` ∧ 止盈≥`MIN_REWARD_PCT`），非盈亏比；`rr_ratio` 只展示。
3. 止损非默认风控，先回测证明正增量。`stop_atr_mult=None` **回退 6×ATR**（≤0 才不设）。同类参数方向**随池变号**。
4. 「信号价」≠「可执行价」：含形态确认取确认完成时点价。5. `feasible` = 有效但**昂贵**（单笔有效、**组合更差**）⇒ 必须写代价。

**B 数据/接口**
6. 盘中 `daily/limit_list_d/kpl_list(今日)` 全 0 行 ⇒ 基准日取最近已完成交易日；`latest_trade_date()` 未收盘已回退。
6a. ★ **本地数据资产**（2026-10-21 盘点，`reports/data-inventory-*.html`）：回测底座 `marketx_*.pkl` = 日线 9 字段 × **668 交易日**（20240102~20261009）× 5,300+ 只；因子底座 `alt_*.pkl` = 日度 **10 字段**（获利盘/筹码偏离×3/主力净额/大单/热度/PE/PB/自由换手）。**行情只有日线，无 30 分钟**；1 分钟仅 `qq_mins_1min.pkl` **716 组抽样**。**线上侧只有 10~14 天**（ladder 12d / member_snapshots 10d / news 实盘 14d），回测却有 2.75 年 ⇒ **梯队结构无法历史复盘**（回测用的是 `limits` 涨停集合，不是梯队）。`data/daily` 是按需缓存（2,039 只、中位 100 根），**不是回测源**。7. MCP「已授权」≠ 业务可用（PandaData `ok:true` 却返 `200103`）⇒ 业务探针失败即判不可用。
8. `pro.news()` 不可回补（用 `major_news`）；`kpl_list` 结算最慢且事后回填，`limit_list_d` 亦回填。
9. 回测 universe **无 PIT** ⇒ 绝对收益降级为相对结论；改 plan/缓存须同改指纹（`PLAN_SCHEMA`+1）。
10. 成分快照必须带 `.vintage` sidecar（后缀不得以 `.json/.jsonl` 结尾）；陈旧 13 天虚高 3.54pp 并**翻转**结论。
11. 题材名→同花顺指数须**钉定+机器校验**（`theme_map.THS_VERIFIED`）：A 股目录/名相符/段位白名单 885,886→884→881→883→703→700/新鲜度，任一不过 ⇒ fail-closed。★ 精确同名跨市场更危险（曾把中国香港 871011.TI 当 A 股）。
12. 日期归一化 `_norm_ymd`→8 位：ISO 透传 `_freshness` 抛 `ValueError` 会**打断整链**；`pro.ths_daily(end_date=)` 只吃 8 位。
13. `verify_themes(max_age_days=0)` + 目标日=今天 ⇒ **必然全剔**，正确行为。
14. 「存在+可解析+字段齐」≠「内容有效」⇒ 内容闸门 `check_data.py --upstream-only`（退 1 = 有问题）；存在性归 `daily_guard`/`check_freshness`，跨模块一致归 `smoke.py`。news 文件名 **ISO**、其余 8 位；`stages` 无文件属正常。15. 报告数字现算（取不到写「—」）；选输入不得用 `st_mtime`；排序不得依赖上游行序。

**Tushare 基本面取数三坑（2026-10-21 实测，`artifacts/panorama_*.py`）**
15a. `fina_indicator` 与 `income`/`cashflow` **更新时点不同步**：可有三季报比率而无三表明细 ⇒ 比率用最新期、**绝对额退到最近齐全期并显式标注**，不得把中报数字挂三季报标题。
15b. 字段名易错：资产负债表应收 = `accounts_receiv`（非 `accounts_recv`）；现金流量表**投资活动** = `n_cashflow_inv_act`（**筹资**才是 `n_cash_flows_fnc_act`）。
15c. `stk_holdertrade` **会返回重复行** ⇒ 按 `(ann_date, holder_name, change_vol, in_de)` 去重；`stk_surv` 不认 `start_date` 过滤（返全历史）。
15d. `check_index_freshness` **19:41 仍 ok=False**（探针最新 20261020）⇒ 收盘后跑 CLI 仍 0 推荐；可用 `pick.run(now=当日16:00)` 走叠加层拿到当日收盘口径（快照时间戳可验真伪）。
15e. ★★ **`check_index_freshness` 单探针会误报**（2026-10-21 20:28 实测）：`ths_daily` 是**按指数分批更新**（当日 885572/886085/881121 已更、885517/886108/885543 未更），探针取「第一个可用」恰好撞上未更新的 885517 ⇒ 报「未更新、大概 0 推荐」，**实际跑出 5 只**。⇒ 该提示只能当“可能有题材被剔”，不能当“今天没好票”；判可用性须按**题材实际用到的指数逐个判**，或用多探针取最新值的最大值。
15f. ★ **推荐数随数据完整度递增**（2026-10-21 同一晚三次）：19:43 叠加层 4 只 → 20:34 部分官方 5 只 → **21:01 全量官方 7 只**。收盘后**越晚跑越完整**，20:00 前跑会漏题材（家电/机器人/AI应用可能整块缺失）。

**C 确定性**
16. 抽样只用 `sampling.stable_sample()`；禁 `list(set)[:k]`。17. 不得用未验证打分排序（实测**负增量**）⇒ 确定性抽样，`candidate_score` 只作标签。
18. sort key 并列须唯一 tiebreak（`ts_code`✅ / `id()`、`hash()`❌）；验收 `PYTHONHASHSEED=1` vs `999` 逐位一致。
19. 口径自洽校验 = `scripts/smoke.py`（端到端断言 + 离线重算 `build_orders` 逐位比对）。20. 测试日期动态取，与 `datetime.now()` 比较须同源时钟。

**D 选股链路**
21. ★ **单一出口 `engine.pick`**：非交易日/盘前→最近完成交易日+官方；交易日 09:15–16:30→今日+**实时合成 bar**；16:30 后→今日+官方。交付 `reports/pick-latest.html`（+`pick-<date>.html`、`data/live/pick_<date>_<HHMM>.json`）并写 `reports/theme_pick_<date>.json`。**stdout 只许表格本体**。
22. ★ 盘中叠加层 `datahub/realtime.py`（唯一注入点）：腾讯 `qt.gtimg.cn` 合成未完成 bar，经 `rate_limit.set_override()` 注入 ⇒ `get_pro()` 不改。只兜底不覆盖；不进回测/不落盘；`amount` 千元、`vol` 手、[47]=涨停价。
23. ★ 题材阶段盘中换源：`ths_daily` 盘中闸门全剔 ⇒ 用成分股实时涨跌等权合成当日 bar。**盘前 <09:15 不启用**（腾讯返回昨收）。
24. ★ 消息链路：`theme_map.build_map`→`resolve_themes`（ladder ∪ 消息，**消息优先**）→`candidate.screen`（纯量价）→`levels`。消息只做题材发现，能否买走量价闸门；`strong_relax` 默认 False。
25. ★「每题材挂几只」是策略参数：默认 **1 只**、**低吸路径**；顺序须「先过入场过滤、再抽样」。回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**。
26. `--capital 0`（默认）= 不看本金 ⇒ `w_pct` 恒 0，并发判据在 `budget` 块；须说明「按止损距离升序取前 `keep_n`，其余标超并发」。
27. 不要传 `--themes`，不要传 `--no-overlay`。
28. 「一股多题材」已落地，证据只够方向：275→358、单笔 +3.199→+4.657%、IS/OOS 同向；★ **代价 = 组合回撤 22.86→30.42%**。
29. 题材池线上/回测**不同源**（回测：`type=='N'` ∧ 段位∈{885,886,881,884} ∧ `count∈[20,200]` ∧ 前 40）；54 点扫描无配置越过 z≥1 ⇒ 维持默认。
30. 盘中 `ladder_<today>.json` 缺失 ⇒ 回退 ≤ as_of 最近一期并写明「落后 N 天」。

**E 产物冻结/卫生**
31. 派生物须带**口径指纹**（含全部会改内容的开关）；命中要**比指纹**；口径变更须**重跑全部比较对象**。回测/线上共用常量须同源（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`）。
32. 已交付派生物不许被静默改写：`datahub/freeze.py` + sidecar `<artifact>.fingerprint`，封存判据 `artifact_date < today`；跨日重写默认**拒绝留旧** + 记 `data/freeze/conflicts.jsonl`。sidecar 后缀**绝不能**以 `.json/.jsonl` 结尾；`--force-refreeze` 只修**从未交付**的坏产物。
33. 两种冻结：`frozen_write_json`（整文件哈希）vs `frozen_write_jsonl_locked`（**按主键分片**）。无 `closed` 行不落键；`facts` 不在主键里会静默失效 ⇒ 抛 `ValueError`。`date_of()` 取**最后一个 8 位数字组**。34. 静态/冻结件**不得嵌「会随运行增长的计数」**；闸门自己也要被审计。
35. 删产物前查引用（`grep -rl` + README）；`reports/theme_pick_*.json`/`playbook_*.json` 连同 `.fingerprint` **一律不得删**。
36. 清理只动「`.gitignore` 覆盖 + 可重建」的派生物（`scripts/prune_cache.py` 默认 dry-run）。禁删：31/35 所列 + `data/news/news_*.jsonl`(+fp) + `.archive/` + `.pd-team*/` + `portfolio_themes_40.pkl`(+`.vintage`) + `plan_g_6.0_6.0_*.pkl` + `*.pre-rerun.bak*` + `artifacts/`。
36a. ★ **禁删件大多在 `data/backtest/cache/` 里**（`plan_g_*` / `pit_931865CSI_*` / `portfolio_themes_40.pkl`），不在 `data/backtest/` 根 ⇒ 核对清单必须 `find data -name`，用 `ls data/backtest/*.pkl` 会漏判「已丢」。
36b. 2026-10-21 实测可安全清：`prune_cache.py --yes`（397MB）+ `--artifacts --yes` + `artifacts/*.png|out|err` + `logs/*.log|out|err` + `**/__pycache__/*.pyc` ≈ **411MB**（2.4G→2.0G）。`logs/automation/` 未确认无读取方，保留。
37. 仓库根不放可执行脚本；不写「就地补丁脚本」。38. 改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。

**F 闸门/运维**
39. `--date` 不硬编码；出报告前过新鲜度门（`resolve_trade_date()`，否则退 3）。修法顺序 `limit_up.engine`→`pick`→`build_playbook`。⚠ 返回**元组**。
40. 无人值守须心跳与告警：`daily_guard.py`（`--begin`/`--step`/`--check`）；软依赖失败记 `skip`。★ **登记与 `--check` 必须严格串行**（并行会误报漏跑并写脏 `ALERTS.md`）。看门狗 `6cd65db2`。Agent Mail 邮箱**未开通** ⇒ 回复即告警通道。
41. 闸门三必查：输入范围（`SKIP_DIRS` 漏 `artifacts/` ⇒ 假红）、可证伪、封条有无读取方。「缺失 vs 取 0」一律 **`is None`**，不得 `x or 默认值`。
42. 环境/基准判据缺数据必须 fail-closed（`env_missing` + `ENV_STALE_MAX_DAYS=15`）；`gate.checks` 条目数变化即判据集变了。
43. 交易日历窗口起点不得硬编码年份（跨年会**静默返回固定旧日期**）；窗口随 `--date` 移动并断言 `<today` 且 `>=today-15d`；豁免写成清单。
44. 机械生成物须接入必跑闸门；改代码后重跑 `gen_scripts_index.py`（`--check` 已并入 `daily_guard` 判据 E）；生成物头部别放「生成日」。
45. 运维：区分来源、断言限范围、降级留痕。① 测试噪音不进生产告警（`freeze.py` 记 `origin`）② `selftest` 禁令只锁代码 ③ 兜底不得只 `pass` ④ 闸门**接得进哪里**比有没有更关键。
46. `grep` 断言行不可靠（行尾截断造假发现）⇒「有无某参数」走 **AST**；报告须记录被推翻的怀疑。
47. 报告复用共享 CSS 类名写错 = 静默无样式（`selftest._report_css_checks()`）；判据须同时命中 `.cls{` 与 `.cls{{`。
48. OOS 检验「持有期」时 OOS 窗口须 ≥ 持有期；协议 A 只由 `--is-days` 决定 ⇒ 跨产物相同，不得横向比较。
49. 「优化」必须交代代价；偏离参数化默认值须先回测证明正增量（几何 `6.0/6.0/120` 仍是定稿值）。
50. 巡检常见误报：① 0 字节 = `__init__.py` ② `ALERTS.md` 按需生成 ③ README「待办」= 计划非死链 ④ 裸 import 的 `config`/`engine` 是 PEP 420 命名空间包 ⑤ 裸 `except:` 全在注释/HTML。★ 遗留：`scripts/` 卫生无闸门；README **P1-1 策略失效监控**仍无（分年 +67.76%→+37.48%→+7.54%）。
51. **跳空两面性**：① 买入端穿透在**定稿池**（`per_theme=1`）占成交 32% 且为正收益主力，全成交池（9999）占比低却为负 ⇒ **报穿透率必须连着池报** ② 卖出端跳空是**稳定净正贡献**，不要规避。工具 `cfg["record_detail"]`。
52. 「还原日内路径」**零收益**（同日双向触发需振幅 ≥12×ATR，定稿几何 **0 例**）⇒ 不引入分钟线；真正敏感点是**跳空**（约 16.7% 离场）。
52a. ★★★ **30 分钟粒度对买入价已实证为负，不要再试**（2026-10-21，124,259 配对样本 / 668 天 / 300 只）：H=5 均值 A(日线触及) **+1.286%** > B(30min单根) +0.850% > C(30min双根) +0.807%，胜率 A 48.62% 亦最高，三个买区深度(3/5/7%)方向一致。**机制**：30min 确认买入价平均贵 **+1.54%**（C +2.21%），挡掉的坏单只值≈1.1pp ⇒ 净亏；且漏掉「回踩当日反弹、收盘站不回」的弹性最好那批。**伪实验陷阱**：过滤条件若写「当日收盘价站住买区」= 日线 `close` 等价（30min 末根即 15:00），根本不用分钟数据。复现 `artifacts/buyzone_30min_study.py`，报告 `reports/study-30min-buyzone-20261021.html`。
52b. `stk_mins` 口径：单只全窗口 2.75 年 = **6084 行 / 0.2s**（未触 8000 上限）；每日 **9 根**；**vol=股、amount=元**（与 daily 的手/千元不同）；`trade_time` 是 `'2024-01-02 09:30:00'`，转 8 位须 `.replace('-','')`。
52c. ★★ **1 分钟对「选股」只有微弱增量、不值得引入**（2026-10-21，150 只 × 433 天 = 64,624 行 × 8 特征）：L4 正交化后只剩 `rv_intraday`(日内已实现波动) 残差 IC **−0.0283 / t=−5.04**、`n_pulse`(分钟脉冲数) **−0.0193 / t=−3.67**，其余 6 个 t<2（=日线因子重述）；但分组 **Q5−Q1 仅 −0.51pp / +0.14pp**，扣成本归零。**决定性对比：日线换手率 `d_turn` IC −0.0645 / t=−9.84，比任何日内特征都强 ⇒「异动」信息用日线换手率就够**。方向只能做负向排除，不能正向选股。复现 `artifacts/build_intraday_features.py` + `test_intraday_signal.py`。
52d. `stk_mins(1min)` 单次上限 **8000 行 ≈ 33 个交易日**；`_PER_INTERFACE["stk_mins"]=60` 保守（18.9s/只），运行时改 **120** ⇒ 6.7s/只。**必须边拉边降维**（算完日特征即丢原始 bar），否则存不下。
53. 执行假设须显式检验（`backtest_exec_reality.py` V0~V4）；口径成立时表述「**收益来源被定位**」；回测结论都要过**可交易性约束**。
54. **策略冻结期已于 2026-10-13 取消**：允许改规则/池只数/阈值/仓位档；取消冻结 ≠ 取消取证（见 49）。
55. ★ **当日舆情必须显式补抓**：`engine.pick` 只读已落盘文件 ⇒ 会**静默回退上一期**。必须调 `ensure_today_news()`，**顺序铁律：在 `resolve_themes()` 之前**（AST 断言）。`as_of != today` ⇒ 不抓取；缺失+禁用 ⇒ `needed=True/ok=False` 不谎报。舆情文件名 **ISO**。
56. ★ **`market_moment()` 是纯钟点判据、与数据可用性脱钩**：`<09:15 preopen/<09:30 auction/<15:00 intraday/<16:30 closing/else closed`。16:30 后判 `closed` 但 `ths_daily` 当晚才更新 ⇒ 题材绑定全 fail-closed、**CLI 直跑必然 0 推荐**。变通 `pick.run(now=16:00)`，**待拍板**。
57. ★ **`pick.run()` ≠ `pick.main()`**：落盘在 `main()` 的 `_write()`；直接调 `run()` 须自补 `pick._write(res)`（曾把 `pick-latest.html` 覆盖成空清单）。
58. ★ **当日舆情刷新安全**：`quant/news/pipeline.py` 用 `frozen_append_lines` = 追加去重（同日允许、跨日拒绝）⇒ 可随时刷新当日舆情。
59. ★ **阶段闸门无任何回测证据**（R8）：生产侧阻断式 fail-closed（`theme_pick.py:398/437`），回测只用 `len(lim & mem) < min_limit`、从未调用 stage 分类器 ⇒ 被剔样本从未计量。
60. ★ **消息链路「只加不减」**：唯一消费者 `theme_map._is_policy_positive`，**negative 零消费者** ⇒ 消息从未用作否决/降级；`strong/weak` 在 fail-closed 下等价。61. `ORDER_TTL=3` 是三处各自定义的模块常量。
62. ★ **专家团 R8 终裁（2026-10-15）**：一把尺先行、并发封顶 2。P0 = 合并尺（只读、`stage=shadow/verifiable=false`、timebox 2 周、否决式 go/no-go）+ 盘中舆情刷新（仅展示层）；P1 = 阶段闸门 OOS、影子台账（须工程级隔离）。不做仓位口径/买区几何/调参。默认**无证据 ≡ no-go**。
63. ★★ **R9 口径铁律**：① 收益必须标仓位口径 —— 回测 `pos10`=单笔 10%，线上 `min(1%÷止损,5%)`≈**4.15%**（2.41 倍）；`pos20` 下 `R-DD 1.55 < 上证 2.02` ⇒ **`pos10` 线上不可达** ② `ENV_POLICY` 在回测出现 **0 次** ⇒ 档位表从未进回测 ③ 分子分母同源（README「42%(46÷110)」与「30.0%」冲突，**以 30.0% 为准**）。
64. ★ `--strict-backtest-universe` 已默认开启：`buy_low > last_close`（打板分支）移入观望并标注；落点 `engine/pick.py::mark_unbacked`。`cont_rate.py` 是状态标签，**严禁进闸门**。
65. ★ **阈值口径不能混**：续板率「日度 20 分位 16.67%」≠「滚动 20 日均值 20 分位 **20.40%**」；用前者判后者 = 把闸门定在 0 分位。2026 触发率 连续滚动 81.9% / 分年 91.4%。当前滚动均值 22.40% ⇒ 可运作。
66. ★ `gen_scripts_index` 会扫描 `reports/` ⇒ 写完报告必须重跑，否则 selftest 假红。
67. ★ **R9 的 `SELL` 不读作看空**：33 月 NW(L=3) t=2.36、年化 CI [+4.9%,+90.6%] 全在零上；但下沿未扣 V1/W4/PIT/费率 ⇒ **SELL 只作用于资本配置**。判死信心仅 30%。
68. ★★ **PIT 成分**：题材级历史成分 tushare 拿不到（`ths_member` 只有当前；`index_weight` 对 `.TI`/`801xxx.SI` 全 0 条）。差距量级：当前 2217 只中 2024 年初无行情者 2.9%（**硬下界**），题材覆盖率中位 98.7%。
69. ★★ **方案 A 已作废**：中证主题指数 ≠ 同花顺题材（半导体 40 只 vs 存储芯片 206 只，Jaccard 13.9%/18.1%）⇒ 替换即换 universe。PIT 只剩「自建快照（2029-Q1，只对未来有效）」或「付费源 `fetch_pit_members.py`」。
70. ★★ **前视偏差上界**：全市场低吸同几何、**机会对齐 `per_theme=12`** ⇒ 题材池 +111.50%/MDD 18.39% vs 全市场 +80.21%/MDD 26.74% ⇒ 题材层边际 ≈ +31pp。⚠ 全市场用 `per_theme=1` 会得 −6.04%；⚠ +111.50% 纯量价，含消息 `C_ths_all` 为 +146.74%，不可混用。复现 `artifacts/pit_reverse.py`。

**G 选股与评估口径（71~93）** —— ★ 全文见 `RESEARCH.md`，日常只需记住 5 条：
- ★★ **单次回测数字不可信**（一配置只有一个确定性实现）：20 盐化实现 +4.9%~+54.4%、中位 +30.4%、σ 13.8pp ⇒ 比较两配置必须 `--seeds 20` 起步，<1σ 写「不可分辨」。
- ★★★ **标签/几何口径决定一切**：正确标签 = `y = 1[挂单成交] × 反弹至止盈`；T+1 口径有效的因子在挂单口径全部不成立；「ATR 压小止盈」已被证伪，别再调离场几何。凡「因子无效」先怀疑标签。
- ★★ **线上口径**：`STOP_ATR_MULT = 12.0`（灾难刹车，`MAX_RISK_PCT=75`），回测 `LIVE_STOP` 已同源；`SELECT_MODE = SELECTOR_SMALL`（2026-10-21 上线，回滚改回 `SELECTOR_RANDOM`）。
- ★★ **引用胜率必须带段**：`small` IS 74.0% / OOS 58.7%（OOS 组合 **−1.89%**，仍亏）/ 全窗口 70.9%（含前视）。容量盈亏平衡 ≈4,242 万。
- ★★ **工程陷阱**：缓存键漏接 ⇒ 多配置输出逐位相同；「配置生效了」≠「链路接通了」（缺特征键会静默退回随机、池≤k 时按 code 序早退）⇒ 切 selector 必须拿真实数据人眼看 + 断言源码含全部特征键。

## 3. 交付约定
- ★★ **09:00 自动化唯一入口 = `scripts/daily_panorama.py`**（2026-10-21 起，替代原来的单跑 engine.pick）：选股 → 读 `result.buy_recommendations` → Tushare 27 接口 → 四硬条件 → 交付 `reports/panorama-<as_of>.html`，约 41s。**不要再手工抄 PICK 字典**；基准日取 pick JSON 的 `as_of`（盘前 ≠ today）。
- ★ **盘中同一套流程**：Tushare 日频（daily/daily_basic/moneyflow/cyq_perf）盘中**无当日数据** ⇒ `apply_intraday()` 用腾讯快照合成 bar；**PE/PB/PS 用价格比例推算**（保持 Tushare 口径可比，腾讯 PB 差 0.7~2% 不可用），**市值/换手/量比用快照实时值**（与 Tushare 一致）；报告必打「⚠ 本次为盘中口径」。盘中 MA20 含未完成 bar 会漂移，买入价下沿随之变属正常。
- ★★ 默认交付件 = `reports/pick-latest.html`；`playbook-<date>.html` 是同口径执行渲染，**不是第二套推荐**。
- ★★ 推送口径 = **`engine.pick` stdout 原样粘贴**（列名/列序由 `MD_COLS`/`MD_ORDER_COLS` 锁死；可下单表 10 列 `#/标的/题材·阶段/现价/买区/止损/止盈/止损距离/路径/在买区?`；免责 `DISCLAIMER` 内嵌；断言在 `selftest._pick_checks()`）。补充说明一律放表格后。
- 其它报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，须带「已知局限」+「不构成投资建议」footer。
- 实盘台账只读聚合，未取价时穿透数记 `None`。计划书带「交付件溯源」块；重写 >0 且用户已按早先版下过单 ⇒ 以早先版为准。
- 「`generated_at` 早于今天」判「基准日未推进」会被旁路 ⇒ 用基准日本身；「基准日≈昨日」长假后不成立 ⇒ 现算 `_gap_info()`。
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py` + `smoke.py` + `gen_scripts_index.py --check`。
- ★ 定时任务：主流水线 `e4f5a7e4`（每交易日 09:00，6 步）；看门狗 `6cd65db2`（11:00，只读）。
- ★ 已作废：`nowcast_intraday.py`/`live_today.py`（旧盘中预览）→ 已被 `engine.pick` 实时叠加层取代，见 `FINDINGS.md §H`。

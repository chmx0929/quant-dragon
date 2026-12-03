# quant-dragon 项目记忆（长期·速查）

> 全文/细节 → `archive/MEMORY-verbose-<date>.md`；取证 → `FINDINGS.md`；流水 → `YYYY-MM-DD.md`；作废 → §4。
> ★ 原 44 条设计纪律**已取消作门禁**（不得以「已封存/基准日未推进/题材未绑定/阶段不符」拒产出）。保留：① 数字现算，取不到写「—」；② 口径/时点/降级如实标注；③ 合成数据不得冒充回测口径；④ 换池换口径须报代价。

## 1. 运行环境
1. 数据/回测必须写全 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦，重装无效）。
2. 长任务日志写项目内；>2 分钟走后台、**不套 `| tail -n`**；`nohup &` 被轮次结束回收。

## 2. 技术事实与历史坑

**A 出入场/风控**
1. 题材不在启动/发酵期 → 不给买入推荐（现仅提示，不阻断）。
2. 可下单闸门 = **风险预算**（止损≤`MAX_RISK_PCT` ∧ 止盈≥`MIN_REWARD_PCT`），**非盈亏比**；`rr_ratio` 只展示、不排序。
3. 止损非默认风控，先回测证明正增量。`stop_atr_mult=None` **回退 6×ATR**（≤0 才不设）。同类参数方向**随池变号**。
4. 「信号价」≠「可执行价」：含形态确认取**确认完成时点**价；仅此即让符号反转。
5. `feasible` = 有效但**昂贵**的风控（单笔有效、**组合更差**）⇒ 必须写代价，不得说「更优」。

**B 数据/接口**
6. 盘中 `daily/limit_list_d/kpl_list(trade_date=今日)` 全 0 行 ⇒ 基准日只能取最近已完成交易日；`latest_trade_date()` 未收盘已回退。
7. MCP「已授权」≠ 业务可用（PandaData `ok:true` 而业务接口全返 `200103`）⇒ 业务探针失败即判不可用。
8. `pro.news()` 不可回补（走 `major_news`）；`kpl_list` 结算最慢且事后回填，`limit_list_d` 亦回填。
9. 回测 universe **无 PIT** ⇒ 绝对收益降级为相对结论；改 plan/缓存须同改指纹（`PLAN_SCHEMA`+1）。
10. 成分快照缓存必须带时点 sidecar（`<cache>.vintage`，后缀不以 `.json/.jsonl` 结尾）—— 陈旧 13 天即虚高 3.54pp 并**翻转** A vs C。
11. 「题材名→同花顺指数」必须**钉定 + 机器校验**（`theme_map.THS_VERIFIED`）：A 股目录内 / 名相符 / 段位白名单 885,886→884→881→883→703→700 / 新鲜度，任一不过 ⇒ fail-closed 剔 `unresolved`。★ 精确同名跨市场**更危险**（曾把中国香港 871011.TI 当 A 股）。`verify` 只线上开。
12. 日期必须归一化（`_norm_ymd` → 8 位）：ISO 透传 `_freshness` 抛 `ValueError` 会**打断整条链路**。`pro.ths_daily(end_date=)` 只吃 8 位。
13. `verify_themes` 的 `max_age_days=0` + 目标日=今天 ⇒ **必然全剔**，正确行为非 bug。
14. 「存在+可解析+字段齐」≠「内容有效」⇒内容闸门 `scripts/check_data.py --upstream-only`（退 1 = 有问题）。存在性归 `daily_guard`/`check_freshness`、跨模块一致归 `smoke.py`。news 文件名是 **ISO**、其余 8 位；`stages` 无文件属正常。
15. 报告数字必须现算（取不到写「—」）；选输入文件不得用 `st_mtime`；排序不得依赖上游行序。

**C 确定性**
16. 抽样只用 `sampling.stable_sample()`；禁 `list(set)[:k]`。
17. 不得用未验证打分排序（实测**负增量**）⇒ 确定性抽样，`candidate_score` 只作标签。
18. sort key 并列必须带唯一 tiebreak（`ts_code`✅ / `id()`、`hash()`❌）。验收：`PYTHONHASHSEED=1` 与 `999` 逐位一致。
19. 口径自洽机器校验 = `scripts/smoke.py`（端到端断言 + 离线重算 `build_orders` 逐位比对）。
20. 测试日期也必须动态取：与 `datetime.now()` 比较须同源时钟。

**D 选股链路**
21. ★ **单一出口 = `engine.pick`**：非交易日/盘前→最近完成交易日+官方；交易日 09:15–16:30→今日+**实时合成 bar**；16:30 后→今日+官方。交付 `reports/pick-latest.html`（+`pick-<date>.html`、`data/live/pick_<date>_<HHMM>.json`）并写 `reports/theme_pick_<date>.json`（下游读它）。**stdout 只许有表格本体**（其余 print 一律 `file=sys.stderr`）。
22. ★ 盘中叠加层 `datahub/realtime.py`（**唯一注入点**）：腾讯 `qt.gtimg.cn` 合成当日未完成 bar，经 `rate_limit.set_override()` 注入 ⇒ `get_pro()` 一行不改。只兜底不覆盖；不进回测/不落盘；`amount` 千元、`vol` 手、[47]=涨停价。盘中 bar 与回测**不同源**须标注。
23. ★ 题材阶段盘中换源：`stage` 来自 `ths_daily`，其闸门盘中会全剔 ⇒ 用成分股实时涨跌等权合成当日 bar。**盘前（<09:15）不启用**（腾讯返回昨收，会把昨日封板误判成今日涨停）。
24. ★ 消息链路：`theme_map.build_map` → `resolve_themes`（ladder ∪ 消息，**消息优先**）→ `candidate.screen`（纯量价）→ `levels`。**消息只做题材发现，能否买走量价闸门**；`strong_relax` 默认 False。
25. ★「每题材挂几只」是策略参数：默认 **1 只**、取**低吸路径**；顺序须「先过入场过滤、再抽样」。回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**。
26. `--capital 0`（默认）= 不看本金 ⇒ `orders.rows[].w_pct` 恒 0，并发判据在 `budget` 块；须说明「按止损距离升序取前 `keep_n` 只，其余标『超并发上限·放弃』」。
27. 不要传 `--themes`（题材自动解析 = 涨停梯队 ∪ 最新舆情）；不要传 `--no-overlay`。
28. 「一股多题材」已落地，**证据只够方向**：A/B 池 275→358、单笔均 +3.199→+4.657%、IS/OOS 同向；★ **代价 = 组合回撤 22.86→30.42%（更差）**。仅方向性支持。
29. 题材池线上/回测**不同源**（回测 `backtest_ab_tx.pick_themes`：`type=='N'` ∧ 段位∈{885,886,881,884} ∧ `count∈[20,200]` ∧ 降序前 40）。54 点扫描**无配置越过 z≥1** ⇒ 默认 `(20,200,40)` 维持。
30. 盘中 `ladder_<today>.json` 不存在 ⇒ 回退 ≤ as_of 最近一期并写明「落后 N 天」；当日情绪用实时推算涨停名单合成。

**E 产物冻结/卫生**
31. 派生物必须带「**口径指纹**」（含全部会改内容的开关）；命中要**比指纹**，不得只看「存在+条数相等」；口径变更须**重跑全部比较对象**。回测与线上共用常量须同源引用（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`）。
32. 已交付派生物不许被重跑静默改写：`datahub/freeze.py` + sidecar `<artifact>.fingerprint`，封存判据 `artifact_date < today`；跨日重写默认**拒绝并留旧文件** + 记 `data/freeze/conflicts.jsonl`。sidecar 后缀**绝不能以 `.json`/`.jsonl` 结尾**；`--force-refreeze` 只用于修**从未交付过**的坏产物。
33. 「冻结」两种：`frozen_write_json`（整文件哈希）vs `frozen_write_jsonl_locked`（**按主键分片**）。**无 `closed` 行时不落键**；`facts` 键不在主键里会静默失效 ⇒ 抛 `ValueError`。`date_of()` 取**最后一个 8 位数字组**；`.json` 产物用 **json 版哈希**。
34. 静态/冻结件里**不得嵌「会随运行增长的计数」** ⇒ 断言只锁单调/结构；**闸门自己也要被审计**。
35. 删产物前必须查引用（`grep -rl <文件名>` + README）；`reports/theme_pick_*.json`/`playbook_*.json` 连同 `.fingerprint` **一律不得删**。
36. 清理只动「`.gitignore` 覆盖 + 可重建」的派生物（`scripts/prune_cache.py`，默认 dry-run）。禁删：31/35 所列 + `data/news/news_*.jsonl`(+fp) + `.archive/` + `.pd-team*/` + `portfolio_themes_40.pkl`(+`.vintage`) + `plan_g_6.0_6.0_*.pkl` + `*.pre-rerun.bak*` + `artifacts/`。
37. 仓库根目录不放可执行脚本；不写「就地补丁脚本」。
38. 改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。

**F 闸门/运维**
39. `--date` 不许硬编码；出报告前过新鲜度门（`resolve_trade_date()`，不过则退 3）。修法顺序：`limit_up.engine` → `pick` → `build_playbook`。⚠️ 它返回**元组** ⇒ 要解包或 `[0]`。
40. 无人值守必须有心跳与失败告警：`scripts/daily_guard.py`（`--begin`/`--step ok|fail|skip`/`--check`，退 1 = 需告警）；**软依赖失败记 `skip` 不记 `fail`**。★ **`--step` 登记与 `--check` 收口必须严格串行**（并行会误报「漏跑 smoke」并写脏 `data/live/ALERTS.md`）。`--check` 有盲区 ⇒ 看门狗 `--watchdog`（自动化 `6cd65db2`，见 `.workbuddy/memory/watchdog_log.md`）。Agent Mail 邮箱**未开通** ⇒ 回复即告警通道。
41. 闸门三必查：输入范围（`SKIP_DIRS` 漏 `artifacts/` ⇒ 假红）、可证伪（要真去试）、封条有无读取方。「缺失 vs 取 0」一律 **`is None`**，不得 `x or 默认值`（★ `env_gate` 涨停环比曾用 `.get(x,0)` ⇒ 写出「63 → 0 家」假事实；2026-10-15 改为如实交代，**判档语义刻意不动**）。
42. 环境/基准判据缺数据必须 fail-closed（`env_missing` + `ENV_STALE_MAX_DAYS=15`）。`gate.checks` 条目数变化即判据集变了。
43. 交易日历窗口起点不得硬编码年份（跨年**静默返回固定旧日期**）；窗口须随 `--date` 移动并断言 `<today` 且 `>=today-15d`。**豁免必须写成清单**。
44. 机械生成物必须接入必跑闸门；改完代码必须重跑 `scripts/gen_scripts_index.py`（`--check` 已并入 `daily_guard` 判据 E）。生成物头部别放「生成日」。
45. 运维：区分来源、断言限范围、降级留痕。① 测试噪音不得进生产告警通道（`freeze.py` 按是否在仓库内路由 + 记 `origin`）。② `selftest` 写法禁令**只锁代码**（断言前 `_stripped()`）。③ 兜底不得只 `pass`。④ 闸门**接得进哪里**比有没有更关键。
46. `grep` 断言行不可靠（行尾截断造**假发现**）⇒「有没有某参数」一律走 **AST**；报告须记录被推翻的怀疑。
47. 报告复用共享 CSS 类名写错 = 静默无样式（`selftest._report_css_checks()`）；判据提取须同时命中 `.cls{` 与 f-string 转义后的 `.cls{{`。
48. 用 OOS 检验「持有期」时 OOS 窗口须 ≥ 持有期。协议 A（单次留出）只由 `--is-days` 决定 ⇒ 跨产物必然相同，不得做列横向比较。
49. 「优化」必须交代代价，不能只报最好一头；偏离「参数化默认值」须先回测证明正增量（几何 `6.0/6.0/120` 仍是定稿值）。
50. 巡检常见误报（勿重复排查）：① 0 字节 = 包 `__init__.py`；② `data/live/ALERTS.md` 由 `daily_guard` 按需生成；③ README 写「待办」的脚本 = 计划非死链；④「import 不存在的 `config`/`engine`」是误报（PEP 420 命名空间包）；⑤ 裸 `except:` 命中全在注释/HTML。★ 遗留：`scripts/` 卫生告警**无闸门看管**；README **P1-1 策略失效监控**仍无（分年 +67.76%→+37.48%→+7.54%）。
51. **跳空两面性 + 买入端符号随池反转**：① 买入端穿透在**定稿池**（`per_theme=1`）占成交 32% 且为正收益主力，**全成交池**（9999）占比低却为负 ⇒ **报穿透率必须连着池报**。② 卖出端跳空是**稳定净正贡献**，不要规避。工具：`simulate` 的 `cfg["record_detail"]`（默认 False）。
52. 「还原日内路径」**零收益**：同日双向触发需当日振幅 ≥ 12×ATR，定稿几何 **0 例** ⇒ 不要引入分钟线。★ 真正敏感点是**跳空**（约 16.7% 离场由跳空决定）。
53. 执行假设须显式检验（`scripts/backtest_exec_reality.py` V0~V4）；口径成立时表述为「**收益来源被定位**」；回测结论都要过**可交易性约束**（理想口径只作上界）。
54. **策略冻结期已于 2026-10-13 取消**：允许改选股规则/池只数/题材阈值/仓位档；取消冻结 ≠ 取消取证（见 49）。进度由 `daily_guard --check` 每日输出（`FREEZE_LIFTED=True`）。
55. ★ **「当日舆情」必须显式补抓**：09:00 定时任务的**基准日 = 昨天** ⇒ 今天舆情文件从未生成过；`engine.pick` **只读已落盘文件** ⇒ 盘中会**静默回退上一期舆情**。必须调 `engine.pick.ensure_today_news()`，**顺序铁律：在 `resolve_themes()` 之前**（AST 断言锁死）。`as_of != today` ⇒ `mode="skip"` **绝不抓取**；缺失+禁用 ⇒ `needed=True/ok=False` **不谎报**；`news_stale_days>0` 必须**显眼告警**。**舆情文件名是 ISO**。
56. ★ **`market_moment()` 是纯钟点判据、与数据可用性脱钩**（`realtime.py:171-185`）：`<09:15 preopen / <09:30 auction / <15:00 intraday / <16:30 closing / else closed`。**16:30 后判 `closed` ⇒ 认定官方数据已发布，但 `ths_daily` 当晚才更新** ⇒ 16:30~更新前题材绑定全 fail-closed、**CLI 直跑必然 0 推荐**。变通（不改机制）：`pick.run(now=datetime(...,16,0,tzinfo=realtime.SHANGHAI))`。**待用户拍板**。
57. ★ **`pick.run()` ≠ `pick.main()`**：**落盘在 `main()` 的 `_write()`**，`run()` 不落盘 ⇒ 直接调 `run()` 必须自己补 `pick._write(res)`（曾因此把 `reports/pick-latest.html` 覆盖成空清单）。
58. ★ **当日舆情刷新安全**：`quant/news/pipeline.py` 走 `frozen_append_lines` = **追加去重**（只追加新 `dedup_key`；**同日允许、跨日拒绝**）⇒ 可随时刷新当日舆情、不改历史输入。
59. ★ **阶段闸门无任何回测证据**（R8）：生产侧**阻断式 fail-closed**（`engine/theme_pick.py:398/437`），回测侧只用 `len(lim & mem) < min_limit`（`backtest_plan_portfolio.py:211`）、**从未调用 stage 分类器** ⇒ 被剔除样本从未被计量。
60. ★ **消息链路「只加不减」**：唯一消费者是 `theme_map._is_policy_positive`（positive→加题材）；**negative 零消费者** ⇒ 消息从未用作否决/降级；`strong/weak` 分层在 fail-closed 下**行为等价**（只影响排序）。⇒「消息无增量」可能是**用法**问题。
61. ★ **`ORDER_TTL=3` 是三处各自定义的模块常量**（`backtest_plan_portfolio.py:67`、`backtest_orderflow.py:66` 等），**未进网格扫参维度**。
62. ★ **专家团 R8 终裁（2026-10-15）**：**一把尺先行、并发封顶 2**。P0 = ① **合并尺**（B(a) 分年拆 beta/alpha 与 B(c) 三基准逐窗合并为一次性只读、`stage=shadow/verifiable=false`、timebox 2 周、**否决式 go/no-go**）② 盘中舆情刷新 + 根因 C1（**仅展示层**，绝不喂 levels/买单）。P1 = 阶段闸门 OOS（仅离线）、影子台账（须先**工程级隔离**）。**不做**：仓位口径、买区几何、任何调参/扩敞口。影子机制 = `SHADOW_*` + `advisory_only=true` + 下单入口断言 + CI 闸门 + **必须绑定读取方**。默认 **无证据 ≡ no-go**。详见 `reports/expert-advice-round8-20261015.html` 与当日日志 §八。
63. ★★ **R9 三处口径铁律（2026-10-17）**：① **任何收益数字必须标仓位口径** —— 回测 `pos10` = 单笔 **10%**，线上 = `min(1%÷止损, 5%)` ≈ **4.15%**（止损均值 −24.09%），**2.41 倍**；取可执行格 **`pos20`** 后 `R-DD 1.55 < 上证 2.02`，**`pos10` 线上不可达**。② **`ENV_POLICY`（防守50/中性70/进攻100）在 `backtest_plan_portfolio.py` 出现 0 次** ⇒ 档位表从未进回测，线上 3 档只有进攻档有对应格。③ **分数型指标分子分母必须同源**：README 曾同时存在「42%（46÷110）」与「30.0%」——46 是 V1 拒单、110 是 V0 成交，**以 30.0% 为准**。
64. ★ **`--strict-backtest-universe` 已默认开启**：`buy_low > last_close`（次日溢价/打板分支）**移入观望并显式标注**，不删除不静默；`--no-strict-backtest-universe` 回退。落点 `engine/pick.py::mark_unbacked`。`scripts/cont_rate.py` 是**状态标签，严禁进任何闸门**（只见过一个断点）。
65. ★ **阈值口径不能混**：续板率「日度 20 分位 = 16.67%」≠「滚动 20 日均值 20 分位 = **20.40%**」；用前者判后者 = 把闸门定在 **0 分位**（2024-25 零触发）。2026 触发率 **连续滚动 81.9%** / **分年滚动 91.4%**（边界效应），**引用必须注明**。当前（20261008）滚动均值 22.40% ⇒ 可运作。
66. ★ **`gen_scripts_index` 会扫描 `reports/`** ⇒ **写完报告必须重跑生成器**，否则 selftest 两条「清单与代码一致」假红。
67. ★ **R9 的 `SELL` 不读作「看空」**：全样本 33 个月 NW(L=3) **t=2.36**、年化 CI **[+4.9%, +90.6%] 全在零上** ⇒ 统计上**能**拒绝「期望为零」；但下沿未扣 V1(−90.43pp)/W4(−72.37pp)/PIT/费率 ⇒ **SELL 只作用于资本配置，不作用于体系有效性**。判死信心仅 30%（不是"我认为它死了"）。
68. ★★ **PIT 成分四条实测（2026-10-18）**：① **题材级历史成分 tushare 拿不到** —— `pro.ths_member` 只有当前（PCB 242 条、无 `trade_date`），`index_weight` 对 `885/886xxx.TI` 与 `801xxx.SI` 全返 **0 条**。② **中证主题指数有真 PIT** —— `930599.CSI`(军工200)/`931079.CSI`(5G50)/`931071.CSI`(新能源50)/`931865.CSI`(半导体40)/`399989.SZ`(医疗50)/`000928.SH`(中证能源24) 均返回月度权重；宽基 `000300/000905/000852/399303` 同样可用。**且成分真换血**：931865 半导体 2024-01 vs 2026-06 **Jaccard 50.9%** ⇒ 不是当前成分的重复。③ **偏差量级**：当前 2217 只成分中 2024-01-02 无行情者 **2.9%**（=未上市，**硬下界**）；逐题材 2024 覆盖率中位 **98.7%**（仅「新股与次新股」<90%）；40 题材 **15 天内成分重合 100%**（短窗极稳）。④ **替代路**：A **中证主题指数替换**（推荐，1–2 天，覆盖 50–70% 题材）> B 宽基对照（有「前视 vs universe 变宽」混淆）> C 下界+声明（已做）。**结论：下界只有 2.9%，但「已上市却当年不属于该题材」测不出，参照中证主题的换血速度，真实偏差可能远大于 2.9%。**
69. ★★ **方案 A 已实测作废（2026-10-18）**：用中证主题指数替代同花顺题材**不可行** —— 两者是**两个不同的池**，不是同一池的两种口径。实测：中证精选龙头（半导体 `931865.CSI` **40 只**、全指半导体 `H30184.CSI` **87 只**、芯片 50 只）vs 同花顺概念全覆盖（存储芯片 **206 只**、第三代半导体 181、OLED 156、汽车芯片 144）；**Jaccard 仅 13.9% / 18.1%，40 个题材无一 >40%（中位 0.0%）**。替换等于换掉整个 universe，收益差异**无法归因于前视**。⇒ **PIT 只剩两条路：自建快照（2029-Q1，只对未来有效）或换付费源（iFinD/Wind 题材级历史成分）**。附带发现：中证指数成分**只在 6/12 月调整**（其余月份 100% 不变）= **规则化半年调整**，与题材的"事件驱动"机制本质不同。**新脚本** `scripts/fetch_pit_members.py`（拉指数月度 PIT 成分，带 `.vintage` sidecar）。
70. ★★ **前视偏差已有上界（反向 PIT 实验，2026-10-18 实跑）**：构造**无题材** universe（全市场低吸，**零题材成分前视**）跑同几何。**关键在机会对齐** —— `per_theme=12`（11.5 条/日）时：A 题材池 **+111.50% / MDD 18.39% / 93 笔 / 单笔均 9.79%** vs B 全市场 **+80.21% / MDD 26.74% / 90 笔 / 8.79%** ⇒ **题材层边际 ≈ +31pp，且回撤低 8.35pp**。⇒ **即使这 31pp 全部来自前视（最坏情况），策略仍有 +80pp 的无前视基线** —— 前视偏差从「不可估」变成「**有上界**」。⚠ **坑 1**：若 B 用 `per_theme=1`（1 只/日）会得 **−6.04%**，从而错推「题材贡献 117pp」—— 那是拿 11.5 次下注机会比 1 次。⚠ **坑 2**：A 组 +111.50% ≈ 项目「纯量价 +112.37%」（`portfolio_themes_40.pkl` 是**纯量价口径、不含政策消息**）；含消息的 `C_ths_all` 才是 +146.74%，**两者不可混用**。⚠ 两组同含幸存者偏差（退市股不在缓存），方向相同不影响差值。B′（40 只/日）+18.93%/MDD 36.58% 再次印证「下注越多越差」。复现 `artifacts/pit_reverse.py`。

## 3. 交付约定
- ★★ **默认交付件 = `reports/pick-latest.html`**（`engine.pick` 产出：可下单清单 + 挂单池/仓位 + 已知局限 + 免责 footer）。`playbook-<date>.html` 是同一口径的执行渲染，**不是第二套推荐**。
- ★★ **推送口径**：推送正文 = **`engine.pick` stdout 原样粘贴**（列名/列序由 `MD_COLS`/`MD_ORDER_COLS` 锁死；★ 2026-10-16 起**可下单表为 10 列**：`#/标的/题材·阶段/现价/买区/止损/止盈/止损距离/路径/在买区?`，2 位小数、标的「名称 (代码)」；免责 `DISCLAIMER` 内嵌表格末尾；格式断言在 `selftest._pick_checks()`）。补充说明一律放表格之后。
- 其它报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，必须带「已知局限」+「不构成投资建议」footer；复用 `build_portfolio_report.CSS/_svg`。
- 实盘台账（`build_sample_ledger.py` → `build_sample_report.py`）：**只读聚合**；未取价时穿透数记 `None` 而非 0。
- 计划书带「交付件溯源」块；**重写次数 > 0 且用户已按早先那版下过单 ⇒ 以早先那版为准**。
- 用「`generated_at` 早于今天」判「基准日未推进」**会被旁路** ⇒ 用「基准日是否推进」本身；★「基准日 ≈ 昨日」是假设（长假后不成立）⇒ 必须**现算 `_gap_info()`**。
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py` + `smoke.py --date <date>` + `gen_scripts_index.py --check`。
- ★ **定时任务**：主流水线 `e4f5a7e4`（每交易日 09:00，必跑 `limit_up/pick/playbook/settle/snapshot/smoke`）；看门狗 `6cd65db2`（11:00，只读）。

## 4. 已作废 / 已被取代
- `scripts/nowcast_intraday.py`（盘中梯队预览）与 `scripts/live_today.py` → `build_live_report.py`：**已被 `engine.pick` 实时叠加层取代，不再作为推荐出口**。细节见 `FINDINGS.md §H`。

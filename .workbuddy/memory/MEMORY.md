# quant-dragon 项目记忆（长期）

> 只放「跨会话必须记住、否则会重复踩坑」的硬事实。依据/取证/脚本地图 → 同目录 `FINDINGS.md`；流水 → `YYYY-MM-DD.md`。
>
> ★ 2026-10-13 **纪律已取消**（用户：「把纪律都去掉」）：44 条设计纪律**不再作门禁**，不得以「已封存 / 基准日未推进 / 题材名未绑定 / 阶段不符」拒绝产出；一律出结果 + 把该说的话写进产物。原文归档 `archive/MEMORY-disciplines-20261013.md`。**保留的事实性要求**：① 数字现算，取不到显示「—」；② 口径/时点/降级如实标注；③ 合成数据不得冒充回测口径。

## 1. 运行环境（硬性）

- 数据/回测脚本必须写全 `E:/anaconda3/python.exe`（托管 Python 的 pandas 被应用控制策略拦截，重装无效）。
- 长任务日志写项目内（`logs/automation/*.log`、`artifacts/`）；>2 分钟用后台，**不套 `| tail -n`**；`nohup &` 会被轮次结束回收。

## 2. 技术事实与历史坑（★ 不是门禁）

**A 出入场与风控**
1. fail-closed：题材不在启动/发酵期 → 不给买入推荐（现仅提示，不阻断）。
2. 可下单闸门 = **风险预算**（止损 ≤ `MAX_RISK_PCT` ∧ 止盈 ≥ `MIN_REWARD_PCT`），不是盈亏比；`rr_ratio` 只展示、不得作排序键。
3. 止损不是默认风控；任何止损设计须先回测证明正增量。⚠️ `stop_atr_mult=None` **回退 6×ATR**（`None` ≠ 不设止损，只有 ≤0 才是）。同类参数方向**随池变号**（D12）。
4. 「信号价」≠「可执行价」：含「形态确认」的信号取**确认完成时点**价；仅此差别就让结论符号反转。`intraday.py` 日内择时无证据改善建仓成本。
5. `feasible` 是「**有效但昂贵的风控工具**」，非收益增强器：单笔有效、**组合更差**（收益低但回撤小），机制是**缩短止损距离**（砍「慢刀」）。必须写明代价，不得说「更优」。

**B 数据与接口**
6. 「最新行情」日频拿不到就是拿不到：盘中 `daily/limit_list_d/kpl_list(trade_date=今日)` 全 0 行 ⇒ 基准日只能是最近已完成交易日；`latest_trade_date()` 已在当日未收盘时回退上一交易日。
7. MCP「已授权」≠ 业务 API 可用：PandaData 实测 `auth_status ok:true` 而**全部业务接口**返 `200103` ⇒ 业务探针失败即判不可用。
8. `pro.news()` 不可回补（走 `pro.major_news`）；⚠️ `kpl_list` 结算最慢且事后回填，`limit_list_d` 亦回填。
9. 回测 universe **无 PIT**（`ths_member` 无 in/out_date）⇒ 绝对收益一律降级为相对结论；改 plan/缓存内容须同时改指纹（`PLAN_SCHEMA`+1）。
10. 成分快照缓存必须带时点标记（sidecar `<cache>.vintage`，后缀不以 `.json/.jsonl` 结尾）—— 陈旧 13 天即让单笔均值虚高 3.54pp 并**翻转** A vs C ⇒ 跨轮比较先对齐成分时点。
11. 「题材名 → 同花顺指数」必须**钉定 + 逐次机器校验**（`theme_map.THS_VERIFIED` + `quant/ths_concept/`），四判据（A 股目录内 / 名字相符 / 段位白名单 885,886→884→881→883→703→700 / 新鲜度）任一不过 ⇒ fail-closed 剔除并记 `unresolved`。★「精确同名」跨市场**更危险**（旧实现不过滤 `exchange`，把中国香港 871011.TI 当 A 股「电气设备」）。`verify` 只线上开。
12. 日期格式必须归一化（`_norm_ymd`：`2026-10-13`/`2026/10/13`/`20261013` → 8 位）⇒ **闸门崩溃 ≠ fail-closed**：ISO 日期透传 `_freshness` 会抛 `ValueError` 打断整条链路。`pro.ths_daily(end_date=)` 也只吃 8 位。
13. `verify_themes` 的 `max_age_days=0` + 目标日=今天（未收盘）⇒ **必然全剔**（同花顺日线收盘后才更新）。正确行为非 bug（线上传上一交易日）。
14. 「文件存在 + 能解析 + 字段齐全」≠「内容有效」⇒ 内容闸门 `scripts/check_data.py --upstream-only`（退 1 = 有问题）。分工：内容归它、存在性归 `daily_guard`/`check_freshness`、跨模块一致性归 `smoke.py`。⚠️ news 文件名是 **ISO**、其余 8 位；`stages` 无文件属正常。
15. 报告结论数字必须从产物现算（取不到显示「—」，绝不回退旧数字）；选输入文件不得用 `st_mtime`；排序不得依赖上游行序。

**C 确定性与校验**
16. 抽样只用 `quant.screen.sampling.stable_sample()`；禁 `list(set)[:k]`（哈希每进程随机化）。
17. 排序不得用未验证打分（按分数 Top-N 实测**负增量**）⇒ 线上确定性抽样，`candidate_score` 只作解释标签。
18. `sort`/`sorted` key 并列必须带唯一 tiebreak（`ts_code` ✅ / `id()`、`hash()` ❌）。验收：`PYTHONHASHSEED=1` 与 `=999` 逐位一致。
19. 交付件口径自洽必须机器校验：`scripts/smoke.py`（端到端断言 + 离线重算 `build_orders` 逐位比对）。
20. 测试里的日期也必须动态取：与 `datetime.now()` 比较时两侧必须同源时钟。

**D 选股链路与参数**
21. ★ **单一出口 = `engine.pick`**（用户指示：不要盘前推荐/盘中预览，每次运行都是一套完整选股推荐）：自动判时点 —— 非交易日/盘前→最近完成交易日+官方；交易日 09:15–16:30→今日+**实时合成 bar**；16:30 后→今日+官方。交付件唯一 = `reports/pick-latest.html`（另有 `pick-<date>.html`、`data/live/pick_<date>_<HHMM>.json`），并写既有口径产物 `reports/theme_pick_<date>.json`（playbook/settle/snapshot/smoke 读它）。⚠️ `force=True` 覆写该 json；**stdout 只能有表格本体**（其余 print 一律 `file=sys.stderr`）。
22. ★ 盘中实时叠加层 `datahub/realtime.py`（**唯一注入点**）：腾讯 `qt.gtimg.cn` 合成当日未完成 bar，经 `rate_limit.set_override()` 代理注入 ⇒ 走 `get_pro()` 的代码**一行不改**即拿当日数据。约束：① 只兜底不覆盖；② 合成 bar 只加在 `daily_history.load_history` 尾部，不写 `_mem`/不落盘/不进回测；③ `amount` 千元、`vol` 手、[47]=涨停价。⚠️ 盘中 bar 与回测（收盘 bar）**不同源**，须如实标注。
23. ★「题材阶段」盘中必须换源：`stage` 板块指数来自 `ths_daily`，其闸门盘中会把题材全 fail-closed 剔 ⇒ 叠加层用成分股实时涨跌等权合成当日 bar。⚠️ **盘前（<09:15）不启用**（腾讯返回昨收，会把昨日封板票误判成今日涨停）。
24. ★ 消息驱动链路：`theme_map.build_map` → `theme_pick.resolve_themes`（ladder ∪ 消息，**消息优先**）→ `candidate.screen`（仍是纯量价）→ `levels`。**消息只做题材发现，能否买一律走量价闸门**；`strong_relax` 默认 **False**。
25. ★「每题材挂几只」是策略参数：默认每题材 **1 只**、池取**低吸路径**；顺序必须「先过入场过滤、再抽样」。⚠️ 回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**（更保守）。
26. `--capital 0`（默认）= 不考虑本金 ⇒ `orders.rows[].w_pct` 恒为 0，并发判据在 `budget` 块；必须说明「按止损距离升序取前 `keep_n` 只，其余标『超并发上限·放弃』」。
27. 不要传 `--themes`（题材自动解析 = 涨停梯队 ∪ 最新舆情，消息优先）；不要传 `--no-overlay`（会关掉实时数据）。
28. 「一股多题材」已落地，**证据只够支持方向**：kpl `theme` 原生多值（98.9% 复合名、均 1.99 标签），旧 `split("、")[0]` 丢一半标签。A/B 池 275→358、成交 186→174、单笔均 +3.199→+4.657%、IS/OOS 同向；★ **代价 = 组合回撤 22.86→30.42%（更差）**；差值 <1 标准误且两池重叠 ⇒ 只能说方向性支持。
29. 题材池线上/回测**不同源**：回测 `backtest_ab_tx.pick_themes` 取 `type=='N'` ∧ 段位∈{885,886,881,884} ∧ `count∈[20,200]` ∧ 成分数降序前 40；线上走 `theme_pick.resolve_themes`。54 点几何扫描**无配置越过 z≥1** ⇒ 默认 `(20,200,40)` 维持；驱动因素是 `topN` 而非成分数区间。
30. 盘中 `ladder_<today>.json` 不存在 ⇒ `engine.pick` 回退 ≤ as_of 最近一期并写明「落后 N 天」；当日情绪用实时推算涨停名单合成。

**E 产物冻结与卫生**
31. 落盘派生物必须带「**口径指纹**」（含全部会改内容的开关）；命中要**比对指纹**，不得只看「文件存在 + 条数相等」；口径变更必须**重跑全部比较对象**。★ 回测与线上共用常量必须同源引用（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`）。
32. 已交付派生物不许被重跑静默改写：`datahub/freeze.py` + sidecar `<artifact>.fingerprint`，封存判据 `artifact_date < today`；跨日重写默认**拒绝并保留旧文件** + 记 `data/freeze/conflicts.jsonl`。⚠️ sidecar 后缀**绝不能以 `.json`/`.jsonl` 结尾**；`--force-refreeze` 仅用于修正**从未交付过**的坏产物。
33. 「冻结」两种：`frozen_write_json`（整文件哈希）vs `frozen_write_jsonl_locked`（**按主键分片**，推进型如 `settlement.jsonl`）。⚠️ **无 `closed` 行时不落键**；`facts` 键不在主键里会静默失效 ⇒ 抛 `ValueError`。⚠️ `date_of()` 取**最后一个 8 位数字组**；`.json` 产物用 **json 版哈希**。
34. 静态/冻结件里**不得嵌入「会随运行增长的计数」** ⇒ 断言只锁单调性或结构；**闸门自己也要被审计**。
35. 删已入库报告/产物前必须查引用（`grep -rl <文件名>` + README）；`reports/theme_pick_*.json`/`playbook_*.json` 连同 `.fingerprint` **一律不得删**；别顺手清掉 `*.pre-rerun.bak*` 与 `artifacts/`。
36. 清理只动「`.gitignore` 覆盖 + 可重建」的派生物（`scripts/prune_cache.py`，默认 dry-run）。禁删：31/35 所列产物 + `data/news/news_*.jsonl`(+fp) + `.archive/` + `.pd-team*/` + `portfolio_themes_40.pkl`(+`.vintage`) + `plan_g_6.0_6.0_*.pkl`；`data/news/backfill/`(438MB)、`data/daily/*.json`(49MB 可重建) 不宜擅删。
37. 仓库根目录不放可执行脚本；不写「就地补丁脚本」。
38. 改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。

**F 闸门与运维**
39. `--date` 不许硬编码；出报告前必须过新鲜度门（`resolve_trade_date()`，不过则退 3）。修法顺序不可颠倒：`limit_up.engine` → `pick` → `build_playbook`。⚠️ 它返回元组 ⇒ 必须解包或 `[0]`。
40. 无人值守任务必须有心跳与失败告警：`scripts/daily_guard.py`（`--begin`/`--step ok|fail|skip`/`--check`，退 1 = 需告警）；**软依赖失败记 `skip` 不记 `fail`**。⚠️ `--check` 有盲区 ⇒ 看门狗 `--watchdog`（自动化 `5ad33aa8`）。Agent Mail 邮箱**未开通** ⇒ 回复即告警通道。
41. 闸门自身三必查：输入范围（`SKIP_DIRS` 漏 `artifacts/` ⇒ 假红）、可证伪性（要真去试）、封条有没有读取方。④ 「缺失 vs 取值 0」一律用 **`is None`**，不得写 `x or 默认值`（闸门假红、报表假绿更危险）。
42. 环境/基准类判据缺数据必须 fail-closed（`env_missing` + `ENV_STALE_MAX_DAYS=15`）。验收法：`gate.checks` 条目数变化即判据集变了。
43. 交易日历窗口起点不得硬编码年份（跨年**静默返回固定旧日期**）；窗口须随 `--date` 移动并断言落在 `<today` 且 `>=today-15d`。**「豁免」必须写成清单**，不得用 `continue` 静默跳过。
44. 机械生成物（清单/索引）必须接入必跑闸门，否则等于不存在。改完代码必须重跑 `scripts/gen_scripts_index.py`（`--check` 已并入 `daily_guard` 判据 E）。⚠️ 生成物头部别放「生成日」。
45. 运维：区分来源、断言限范围、降级留痕。① 测试噪音不得进生产告警通道（`freeze.py` 按「是否在仓库内」路由 + 记 `origin`）。② `selftest` 写法禁令**只锁代码**（断言前 `_stripped()`）。③ 兜底不得只 `pass`。④ 闸门**接得进哪里**比有没有更关键（并入 `daily_guard --check` 即白拿必跑 + 看门狗）。
46. `grep` 断言行不可靠（行尾截断造**假发现**）⇒「有没有某参数」一律走 **AST**；报告里必须记录被推翻的怀疑。
47. 报告复用共享 CSS 类名写错 = 静默无样式（`selftest._report_css_checks()`）；判据提取须同时命中 `.cls{` 与 f-string 转义后的 `.cls{{`。
48. 用 OOS 检验「持有期」类维度时，OOS 窗口必须 ≥ 持有期本身。⚠️ 协议 A（单次留出）只由 `--is-days` 决定 ⇒ 跨产物必然相同，不得做表格列横向比较。
49. 「优化」必须交代代价，不能只报最好的一头；偏离「参数化默认值」须先回测证明正增量（几何 `6.0/6.0/120` 仍是定稿值）。
50. 巡检常见误报（已核实，勿重复排查）：① 0 字节文件 = 包 `__init__.py`；② `data/live/ALERTS.md` 由 `daily_guard` 按需生成；③ README 里 `quant/backtest/common.py`、`scripts/strategy_health.py` 写「待办」⇒ 计划非死链；④「import 不存在的 `config`/`engine`」是误报（PEP 420 命名空间包）；⑤ 裸 `except:` 命中全在注释/HTML。★ P1：`scripts/` 59 条卫生告警**无闸门看管**；README 的 **P1-1 策略失效监控**仍无。
51. **跳空两面性 + 买入端符号随池反转**：① 买入端穿透（接飞刀）在**定稿池**（`per_theme=1`）占成交 32% 且为正收益主力；**全成交池**（9999）占比低却为负。⚠️ **报穿透率必须连着池一起报**。② 卖出端跳空是**稳定净正贡献** ⇒ 跳空是收益来源，不要规避。工具：`simulate` 的 `cfg["record_detail"]`（默认 False ⇒ 逐位不变）。
52. 「还原日内路径」对本系统**零收益**：同日双向触发需当日振幅 ≥ 12×ATR，定稿几何下 **0 例** ⇒ 不要再引入分钟线。★ 真正敏感点是**跳空**（约 16.7% 离场由跳空决定）。
53. 执行假设必须显式检验（`scripts/backtest_exec_reality.py` V0~V4）；缺省口径机制成立时表述为「**收益来源被定位**」而非「偏乐观」。回测结论都要过**可交易性约束**（理想口径只作上界）；无未来函数。
54. **策略冻结期已于 2026-10-13 取消**（原话「取消纪律31」；对话里「纪律 31」即本条）：允许改选股规则/池只数/题材阈值/仓位档；★ 但**取消冻结 ≠ 取消取证**（见 49）。进度由 `daily_guard --check` 每日输出（`FREEZE_LIFTED=True`）。
55. ★ **「当日舆情」不是自动来的 —— 必须显式补抓**：定时任务 09:00 跑的是**基准日 = 昨天**（`latest_trade_date()` 未收盘时回退上一交易日）⇒ **今天的舆情文件从来没被生成过**；而 `engine.pick` **只读已落盘文件**，盘中（`as_of`=今天）会**静默回退上一期舆情**、正文却写「最新舆情」（口径与实际不符）。⇒ 必须调 `engine.pick.ensure_today_news()`，且**顺序铁律：在 `resolve_themes()` 之前**（后者内部已按旧文件取值，先解析再补抓等于白抓；已加 AST 断言锁死）。默认开启，`--no-fetch-news` 可关；`as_of != today` ⇒ `mode="skip"` **绝不抓取**；缺失+禁用 ⇒ `needed=True/ok=False` **不谎报**；补抓以「文件是否真出现」判成功（不看退出码）。`news_stale_days > 0` 必须在推送里作**显眼告警**。⚠️ **舆情文件名是 ISO**（`news_2026-10-14.jsonl`，非 8 位）⇒ `news_paths()` 两种命名都认。

## 3. 交付约定

- ★★ **默认交付件 = `reports/pick-latest.html`**（`engine.pick` 产出；含可下单清单 + 挂单池/仓位 + 已知局限 + 免责 footer）。`playbook-<date>.html` 是同一口径的执行渲染，**不是第二套推荐**。
- ★★ **推送口径**（2026-10-13 用户指示「以后每次定时任务的推送也按这个表格格式推送」）：推送正文 = **`engine.pick` 的 stdout 原样粘贴**。列名/列序由 `MD_COLS`/`MD_ORDER_COLS` 锁死；免责 `DISCLAIMER` **内嵌表格末尾**。★ 铁律：**stdout 只能有表格本体**（其余 print 必须 `file=sys.stderr`）。9 条格式断言在 `selftest._pick_checks()`（stdout 纯度、两表列名按序、每表竖线数一致、空结果写「（无）」、未绑定题材不得渲染成 `板块处于「」`）。**补充说明一律放表格之后**。
- 报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，必须带「已知局限」+「不构成投资建议」footer；复用 `build_portfolio_report.CSS/_svg`。
- 对用户交「**动作清单**」（买什么/什么价/止损止盈/买多少/什么情况不买）→ 现由 `engine.pick` 直接给出（内部复用 `build_playbook.build_orders`/`env_gate`/`compute_budget`）。
- 实盘台账（`build_sample_ledger.py` → `build_sample_report.py`）：**只读聚合**；基线 `plangeom_*.json`（判据 `per_theme==1 ∧ max_pos==20 ∧ 无 plan_per_theme`）；⚠️ 未取价时穿透数记 `None` 而非 0。
- 计划书带「交付件溯源」块（`input_fingerprint`/`delivered_at`/`restatements`）；**重写次数 > 0 且用户已按早先那版下过单 ⇒ 以早先那版为准**。
- ⚠️ 用「`generated_at` 早于今天」判「基准日未推进」**会被旁路** ⇒ 用「基准日是否推进」本身。★「基准日 ≈ 昨日」是假设（长假后不成立）⇒ 必须**现算 `_gap_info()`**。
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py` + `smoke.py --date <date>` + `gen_scripts_index.py --check`。
- ★ **定时任务**：主流水线 `e4f5a7e4`（每交易日 09:00，必跑步骤名 `limit_up / pick / playbook / settle / snapshot / smoke`）；看门狗 `5ad33aa8`（11:00，只读）。

## 4. 已作废 / 已被取代

- `scripts/nowcast_intraday.py`（盘中「梯队预览」）与 `scripts/live_today.py` → `build_live_report.py`（`reports/live-action-<date>.html`，`pro.rt_tick` 快照）：**已被 `engine.pick` 实时叠加层取代，不再作为推荐出口**（前者仅供情绪预览、后者仅供纯行情快照）。技术细节（腾讯批量/前缀/gbk/[47]=涨停价、买区容差 `px ≤ 上沿×1.005`）见 `FINDINGS.md` §H。

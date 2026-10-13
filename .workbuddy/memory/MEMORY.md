# quant-dragon 项目记忆（长期）

> **只放「跨会话必须记住、否则会重复踩坑」的硬事实，每条 1~2 行。**
> 依据 / 推导 / 取证 / 脚本地图 / **历次压缩前全文** → 同目录 `FINDINGS.md`；日常流水 → `YYYY-MM-DD.md`。
>
> ★★ **2026-10-13：纪律已取消（用户明确指示「把纪律都去掉」）。**
> 本文件原有的 44 条「设计纪律」**不再作为门禁/阻断条件**：不再以「已封存」「基准日未推进」
> 「题材名未绑定」「阶段不符就拒绝出结果」等理由拒绝产出，一律**出结果 + 把该说的话写进产物**。
> 保留的只是**事实性要求**（不是门禁）：① 数字一律现算，取不到显示「—」，绝不回退旧数字；
> ② 口径/时点/降级如实标注；③ 合成数据不得冒充回测口径。
> **纪律原文与全部取证已非破坏性归档到 `archive/MEMORY-disciplines-20261013.md`** ——
> 下面第 2 节改为「技术事实与历史坑」：读它**避免重复踩坑**，但**不要再拿它当阻断理由**。

## 1. 运行环境（硬性）

- 数据 / 回测脚本**必须写全 `E:/anaconda3/python.exe`**（托管 Python 的 pandas 被应用控制策略拦截，**重装无效**）。
- 长任务日志写**项目内**（`logs/automation/*.log`）；>2 分钟用后台，**不套 `| tail -n`**（憋输出）；`nohup &` 会被轮次结束回收 ⇒ 前台 + `timeout`。

## 2. 技术事实与历史坑（★ 不是门禁；完整上下文见 `FINDINGS.md`）

1. **fail-closed**：题材不在启动 / 发酵期 → 不给买入推荐。
2. **可下单闸门 = 风险预算**（止损 ≤ `MAX_RISK_PCT` 30% ∧ 止盈 ≥ `MIN_REWARD_PCT` 10%），**不是盈亏比**；`rr_ratio` 只展示、**不得作排序键**。
3. **无未来函数**；「已知局限」必须如实写；回测结论都要过**可交易性约束**（理想口径只作上界）。
4. 抽样只用 `quant.screen.sampling.stable_sample()`；禁 `list(set)[:k]`（哈希每进程随机化）。
5. **排序不得用未验证打分**（按分数 Top-N 实测**负增量**）⇒ 线上确定性抽样，`candidate_score` 只作解释标签。
6. `sort`/`sorted` key 并列时**必须带唯一确定 tiebreak**（`ts_code` ✅ / `id()`、`hash()` ❌）。验收：`PYTHONHASHSEED=1` 与 `=999` 各跑一次逐位一致。
7. **止损不是默认风控**；任何止损设计须**先回测证明正增量**。⚠️ `stop_atr_mult=None` **回退 6×ATR** ⇒ `None` ≠ 不设止损（**只有 ≤0 才是**）。★ 同类参数方向**随池变号**（见 42）。
8. 改过分类器 / 筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。
9. **落盘派生物必须带「口径指纹」**（含**全部会改内容的开关**）；命中要**比对指纹**，不得只看「文件存在 + 条数相等」；**口径变更必须重跑全部比较对象**，结论连着口径一起报。
10. **回测与线上共用常量必须同源引用**（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`）。
11. **`--date` 不许硬编码；出报告前必须过新鲜度门**（`resolve_trade_date()`；不过则退出码 3）。修法顺序不可颠倒：`limit_up.engine` → `theme_pick` → `build_playbook`。
12. **★ 消息驱动选股（用户初衷）**：`theme_map.build_map` → `theme_pick.resolve_themes`（ladder ∪ 消息，**消息优先**）→ `candidate.screen`（**仍是纯量价**）→ `levels`。**消息只做题材发现，能否买一律走量价闸门**；`strong_relax` **默认 False**；政策工具词**必须短语化**；题材名**必须过 `THS_VERIFIED`**（白名单 + **机器可校验的固定绑定**，见 45；写错**静默作废**）；`pro.news()` 不可回补（走 `pro.major_news`）。⚠️ `kpl_list` **结算最慢且事后回填**。
13. **★ 交付件口径自洽必须机器校验**：`scripts/smoke.py`（端到端断言 + 离线重算 `build_orders` 逐位比对）。
14. **★ 执行假设必须显式检验**（`scripts/backtest_exec_reality.py` V0~V4）；缺省口径机制上成立时表述为「**收益来源被定位**」而非「偏乐观」。
15. **★ 无人值守任务必须有心跳与失败告警**：`scripts/daily_guard.py`（`--begin` / `--step ok|fail|skip` / `--check`，退出码 1 = 需告警）。**软依赖失败记 `skip` 不记 `fail`**。⚠️ `--check` 有盲区 ⇒ 看门狗 `--watchdog`（自动化 `5ad33aa8`，11:00）。Agent Mail **邮箱未开通** ⇒ **回复即告警通道**。
16. **★ 回测 universe 无 PIT**（`ths_member` 无 in/out_date）⇒ **绝对收益一律降级为相对结论**。改 plan / 缓存内容必须同时改指纹（`PLAN_SCHEMA` +1）。★ **同族**：**成分快照缓存必须带时点标记**（sidecar `<cache>.vintage`，后缀不以 `.json/.jsonl` 结尾）—— 仅陈旧 **13 天**就让单笔均值虚高 **3.54 pp** 并**翻转** A vs C ⇒ **跨轮比较必须先对齐成分时点**。
17. **★ 不得以「口径更自洽」为由改动止盈 / 止损基准价或买卖点几何** ⇒ **参数化默认值即定稿值**，偏离须先回测证明正增量。
18. **★「优化」必须交代代价**，不能只报最好的一头。
19. **★ 环境 / 基准类判据缺数据必须 fail-closed**（`env_missing` + `ENV_STALE_MAX_DAYS=15`）。验收法：`gate.checks` 条目数变化即判据集变了。
20. **★ 报告结论数字必须从产物现算**（取不到显示「—」，**绝不回退旧数字**）；输入文件选择**不得用 `st_mtime`**；排序**不得依赖上游行序**。
21. **★ 仓库根目录不放可执行脚本；不写「就地补丁脚本」**。回测缓存走 `quant/backtest/cache.py`；清理走 `scripts/prune_cache.py`（默认 dry-run）。★ **别顺手清掉** `*.pre-rerun.bak.json` 与 `artifacts/`。
22. **★「每题材挂几只」是策略参数，须与回测定稿同源**：默认**每题材 1 只**、池取**低吸路径**。**顺序必须「先过入场过滤、再抽样」**。⚠️ 回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**（更保守）。
23. **★ 已交付派生物不许被重跑静默改写**：`datahub/freeze.py` + sidecar `<artifact>.fingerprint`，封存判据 `artifact_date < today`；跨日重写默认**拒绝并保留旧文件** + 记 `data/freeze/conflicts.jsonl`。⚠️ sidecar 后缀**绝不能以 `.json`/`.jsonl` 结尾**；`--force-refreeze`（记 `forced`）仅用于修正**从未交付过**的坏产物。
24. **★ 删已入库报告 / 产物前必须查引用**（`grep -rl <文件名> --include=*.py` + `README.md`）；`reports/theme_pick_*.json` / `playbook_*.json` 连同 `.fingerprint` **一律不得删**。
25. **★ 测试里的日期也必须动态取**：凡与 `datetime.now()` 比较，**两侧必须取自同一时钟**。
26. **★「冻结」有两种**：`frozen_write_json`（整文件哈希）vs `frozen_write_jsonl_locked`（**按主键分片**，推进型如 `settlement.jsonl`）。⚠️ **无 `closed` 行时不落键**；`facts` 键不在主键里会静默失效 ⇒ 直接抛 `ValueError`。
27. **★「文件存在 + 能解析 + 字段齐全」≠「内容有效」** ⇒ 内容级闸门 `scripts/check_data.py --upstream-only`（退出码 1 = 有问题）。分工：内容归它、存在性归 `daily_guard`/`check_freshness`、跨模块一致性归 `smoke.py`。⚠️ **news 文件名是 ISO**、其余 8 位；排除 `.fingerprint`/`.pre-rerun.bak`；`data/stages/stage_<date>.json` **非每日产出**。
28. **★ 冻结覆盖 10 类，「体检名单」必须与「产出方接线」同时改**。⚠️ `date_of()` 取**最后一个 8 位数字组**；**同一常量只允许一份**；`.json` 产物**必须用 json 版哈希**（text 版含 `generated_at` ⇒ 每天误报漂移）。
29. **★ 策略冻结期已于 2026-10-13 经用户明确指示取消**（原话「取消纪律31」；对话里所称「纪律 31」即**本条**）。⇒ **允许**改选股规则 / 池只数 / 题材阈值 / 仓位档。**★ 但取消冻结 ≠ 取消取证**：偏离「参数化默认值」仍须**先回测证明正增量 + 交代代价**（纪律 17/18），**不得只看最优的一头**（报边际效应与 IS/OOS）。几何 `6.0/6.0/120` 仍是定稿值。改口径须**同步更新指纹并重跑全部比较对象**（纪律 9/16）。进度仍由 `daily_guard --check` 每日输出（`FREEZE_LIFTED=True`）。
30. **★ 静态 / 冻结件里不得嵌入「会随运行增长的计数」** ⇒ 断言**只锁单调性或结构**。**闸门自己也要被审计**。
31. **★ 机械生成物（清单 / 索引）必须接入必跑闸门**，否则等于不存在。改完代码**必须重跑** `scripts/gen_scripts_index.py`（`--check` 已并入 `daily_guard` 判据 E）。⚠️ 生成物头部**别放「生成日」**。
32. **★ 交易日历窗口起点不得硬编码年份**（跨年**静默返回固定旧日期**）；窗口须随 `--date` 移动并断言落在 `<today` 且 `>=today-15d`。同类：**「豁免」必须写成清单**，不得用 `continue` 静默跳过。
33. **★ 运维日志区分来源、断言限范围、降级留痕**：① 测试噪音不得进生产告警通道（`freeze.py` 按「是否在仓库内」路由 + 记 `origin`）。② `selftest` 的「写法禁令」**只锁代码**（断言前先 `_stripped()`，否则**误报**）。③ **兜底不得只 `pass`**（降级须 stderr 告警 + 计数）。④ 闸门**接得进哪里**比有没有更关键（并入 `daily_guard --check` 即白拿「必跑 + 看门狗保护」）。
34. **★ 闸门自身三项必查：输入范围、可证伪性、封条有没有读的人**（R7）。① 输入范围显式界定（`SKIP_DIRS` 漏 `artifacts/` ⇒ 假红）。② 可证伪性要真去试（注入假数据看会不会红）。③ **封条必须有读取方**。④ **「区分缺失 vs 取值为 0」一律用 `is None`**，不得写 `x or 默认值`（闸门假红；报表里则假绿，更危险）。
35. **★ 用 `grep` 断言行不可靠，行尾截断会造「假发现」**。**「有没有某个参数」一律走 AST**；报告里**必须记录被推翻的怀疑**。
36. **★ 报告复用共享 CSS 时类名写错 = 静默无样式**（闸门 `selftest._report_css_checks()`）。★ 判据提取**必须同时命中 `.cls{` 和 f-string 转义后的 `.cls{{`**。扫描范围显式界定；豁免与排除**一律写成清单** + 「清单未陈旧」断言。⚠️ 改共享 CSS **只影响重建后的报告**。
37. **★ 用 OOS 检验「持有期」类维度时，OOS 窗口必须 ≥ 持有期本身**。⚠️ **协议 A（单次留出）只由 `--is-days` 决定 ⇒ 跨产物必然相同**，不得做表格列横向比较。
38. **★ MCP 层「已授权」≠ 业务 API 可用**：PandaData 实测 `auth_status ok:true` 而**全部业务接口**返回 `200103` ⇒ **业务探针失败即判数据源不可用**；依赖它的专家团会诊按**失败关闭**只报阻塞、**不出结论**（零伪造）。
39. **★ 风险预算闸门（`feasible`）是「有效但昂贵的风控工具」，不是收益增强器** —— 单笔维度有效、**组合维度反而更差**（收益更低但回撤更小）。机制：**不是减少止损次数而是缩短止损距离** ⇒ 砍掉的是「慢刀」。**必须写明这条代价**，**不得**说成「更优/优选」。脚本 `scripts/backtest_feasible_gate.py`。
40. **★「还原日内路径」对本系统零收益 —— 日线 OHLC 对离场判定已足够精确**：同日双向触发需当日振幅 ≥ **12×ATR**，定稿几何下 **0 例** ⇒ **不要再为「日内路径」引入分钟线**。★ 真正的口径敏感点是**跳空**（约 **16.7%** 离场由跳空决定）。
41. **★「信号价」≠「可执行价」**：含「形态确认」的信号，成交价一律取**确认完成时点**价；仅此一处差别就让结论**符号反转**。★ 附带：`intraday.py` 日内择时**无证据改善建仓成本**。
42. **★「跳空」两面性，且「买入端」符号随池反转**：① **买入端穿透（接飞刀）**在**定稿池**（`per_theme=1`）占成交 **32%**、且为正收益主力；**全成交池**（9999）占比低却为负 ⇒ **符号随池反转**（同 7）。⚠️ **报穿透率必须连着池一起报**。② **卖出端跳空**是**稳定净正贡献** ⇒ **跳空是收益来源，不要规避**。工具：`simulate` 的 `cfg["record_detail"]`（默认 False ⇒ 逐位不变）。
43. **★「题材名 → 同花顺指数」必须限定 A 股 + 校验新鲜度**（2026-10-13 P0）：原 `find_ths_index` **不过滤 `exchange`** ⇒ 中国香港 `871011.TI` 被当作 A 股「电气设备」（且停更）、「电子商务」A 股不存在却用 HK 指数判出「退潮期」。⇒ 三判据缺一不可：① `exchange=="A"`；② 官方 `type`∈{N,I,S,TH} + 段位优先序（**885/886→884→881→883→703→700**）；③ **新鲜度**（最新交易日 ≥ 目标日 − `max_age_days`），否则换候选、全不新鲜则 **fail-closed + 给出原因**。★ **「精确同名」在跨市场名字空间里不是「更准」而是「更危险」**。实现 `quant/ths_concept/`；旧实现保留 `find_ths_index_legacy`。⚠️ **一票多标签**（全库均 7.9/股）因 `ths_member` 无 in/out_date ⇒ **无 PIT**（见 16）⇒ **未接主链路，须先回测**。
44. **★ 回测题材池 = 同花顺概念，线上题材池 = kpl 标签 ∪ 消息 —— 本来就不同源**（2026-10-13）：回测 `backtest_ab_tx.pick_themes` 取 `type=='N'` ∧ 段位∈{885,886,881,884} ∧ `count∈[20,200]` ∧ 成分数降序前 40；线上走 `theme_pick.resolve_themes`。⇒ **任何「回测 vs 线上」收益差先要对齐题材池口径**。★ 同池几何 54 点扫描（`scripts/backtest_theme_geometry.py`）：**无配置越过 z≥1**（最优 z=1.12 且 OOS 不守）⇒ **默认 `(20,200,40)` 维持**；**驱动因素是 `topN` 而非成分数区间**（原假设被推翻）。⚠️「换口径无增量」已因快照 vintage 未对齐而**被部分推翻**（见 16）。
45. **★「一股多题材」已落地，但证据只够支持方向 —— 不得说「更优」**（2026-10-13，用户明确放行）：kpl `theme` **原生多值**（实测 **98.9%** 的股票·日是复合名、均 **1.99** 个标签），旧实现 `split("、")[0]` **丢掉约一半标签**。落地 = `theme_pick.split_theme_names` / `expand_ladder_themes(multi=True)`（**纯函数**，另有 `--ladder-single` 回退）。A/B（`scripts/backtest_theme_multilabel.py`，`S_only==0` 证 M⊇S）：池 275→358、挂单 +25%、成交 186→**174**、单笔均 +3.199→**+4.657%**、IS/OOS **同向**（OOS −2.798→**+1.114%**）；★ **代价 = 组合回撤 22.86→30.42%（更差）**；★ 差值 **<1 个标准误**且两池**同源重叠 ⇒ 非独立样本** ⇒ **只能说方向性支持**。⚠️ 组合层不可比（`per_theme=1`/`max_pos=20` 的**席位竞争随池变宽而变**）。
46. **★「题材名 → 指数」必须钉定 + 逐次机器校验，不得各处子串匹配**（2026-10-13）：`theme_map.THS_VERIFIED` 为 `{name:{ts_code,count,note}}`，`resolve_pinned` 四条判据（A 股目录内 / **名字相符** / 段位白名单 / 新鲜度）任一不过 ⇒ **fail-closed 剔除**并记 `unresolved`（`build_map(verify=True)`、`theme_pick.theme_index` + `unresolved_themes`）。`verify` **只在线上开**（回测 668 天 × 8 题材 = 5000+ 次调用）。★ 线上实测（`--date 20261012`）：**8/8** 白名单题材 ok；**「电气设备」「电子商务」A 股根本无可用指数**（停更 / 无同名，目录 1532 条）⇒ 已在结果里 `binding_failed` 标注，**不再静默**。⚠️ 绑不到的题材**不得**渲染成 `板块处于「」` 空块。★ 同日**唯一可买题材「智能电网」正是展开出来的第 2 个题材**。

47. **★ 日期格式必须归一化；「闸门崩溃 ≠ fail-closed」**（2026-10-13 实测修复）：`quant/ths_concept/resolve.py::_norm_ymd` 把 `2026-10-13` / `2026/10/13` / `20261013` 统一成 8 位（无法识别则**原样返回、不猜不抛**，下游 `except ValueError` 判「不新鲜 ⇒ 拒绝」仍是 fail-closed）；已在 `resolve_theme` / `resolve_pinned` 入口与 `_freshness` 内归一。⚠️ **踩坑原状**：`verify_themes` 把 **ISO 日期**（`news_<date>.jsonl` 的**文件名口径**，人工/分析路径很自然这么传）透传给 `_freshness`，`strptime(date,"%Y%m%d")` 直接抛 `ValueError` —— 本该判红的闸门把**整条链路打断**，且报错与业务无关。同类：`pro.ths_daily(end_date=)` 也只吃 8 位。
48. **★ `verify_themes` 的 `max_age_days=0` 意味着「目标日=今天（未收盘）」必然全数剔除**（2026-10-13 实测）：同花顺指数日线**收盘后**才更新（`ths_daily` 最新 = 上一交易日），所以拿**今天**当目标日做「舆情 → 题材」映射 ⇒ **每个题材都判「停更」被 fail-closed 剔除**。这是**正确行为、不是 bug**（线上 `theme_pick` 传的是**上一交易日**基准日，故正常）。⇒ **盘中想看「今日舆情指向哪些题材」只能用观察口径（`build_map(verify=False)`），并必须标注未过新鲜度闸门**。
49. **★「最新行情」日频拿不到就是拿不到，别用盘中数据冒充**（2026-10-13 实测）：盘中（14:0x）`pro.daily/limit_list_d/kpl_list(trade_date=今日)` **全部 0 行**（同日 `daily(上一交易日)` = 5561 行正常）⇒ **行情基准日只能是最近已完成交易日**。能更新的只有 `pro.rt_tick` **实时快照**（走 `scripts/live_today.py` → `data/live/live_<YYYYMMDD_HHMM>.json` → `scripts/build_live_report.py` → `reports/live-action-<date>.html`）。★ 真正的「最新舆情 + 最新行情」合并**必须等 15:00 收盘后**用 `--date <today>` 重跑。⚠️ **`theme_pick` 要求「舆情日期 == 行情基准日」**（`build_news_map(date)` 按 `date` 取 `news_<date>.jsonl`）⇒ 二者不可分设，除非新增开关（本轮**未**加）。

50. **★ 盘中「梯队预览」可做，但必须换源 + 排除 ST + 明示非回测口径**（2026-10-13 新增 `scripts/nowcast_intraday.py`）：日频源（`daily`/`limit_list_d`/`kpl_list`/`ths_daily`）盘中全 0 行，但**实时行情可得** —— 腾讯 `qt.gtimg.cn` **批量 300 只/请求、全市场约 17s**（`sh`/`sz`/**`bj`** 前缀，北交所用 `sz` 取不到；需 **gbk** 解码；**字段 [47] 就是涨停价**，不要自己算各板块舍入）。推算涨停 = 「现价 == 涨停价」，**验证：20261012 推算 47 / 官方 `limit_list_d(limit='U')` 46 / 交集 46 / 官方有推算无 = ∅**，多出的 1 只是 `*ST仕净` ⇒ **排除 ST 后 46 = 46 完全一致**。连板用官方 `limit_times + 1` 递推（比 `ladder.boards` 覆盖全：46 vs 39）。★ **用途仅限「情绪状态预览」**（涨停家数环比 / 最高板 / **题材延续率 = 昨日题材涨停股今日还封几只**），**不得产出买入清单**（盘中 bar 未完成，与日线收盘口径不同源，纪律 17）；`caveats` 已把「非回测口径 / 不构成买入清单 / 单次快照不是今日结论」写成断言。

45. **★★ 统一选股入口 = `engine/pick.py`（2026-10-13，用户指示「不要盘前推荐+盘中预览，每次运行都是一套完整的基于最新舆情和数据的选股推荐」）**：`python -m engine.pick` 自动判时点 —— 非交易日/盘前→最近完成交易日+官方；交易日 09:15–16:30→今日+**实时合成 bar**；16:30 后→今日+官方。交付件**只有一个**：`reports/pick-latest.html`（+ `pick-<date>.html` / `data/live/pick_<date>_<HHMM>.json`）；同时写既有口径产物 `reports/theme_pick_<date>.json`（build_playbook/settle/snapshot/smoke 读它）。**回归证据**：`--date 20261012 --no-overlay` 与已交付结论**逐位一致**（buy 4 只同 codes、挂单池 1 只 = 中国西电 601179.SH）。⚠️ 它 `force=True` 覆写 theme_pick_<date>.json（用户已取消封存门禁）。
46. **★★ 盘中实时叠加层 `datahub/realtime.py`（唯一注入点）**：日频四源（`daily`/`limit_list_d`/`kpl_list`/`ths_daily`）盘中**全 0 行** ⇒ 之前只能另开「盘中预览」脚本。现用腾讯 `qt.gtimg.cn`（免鉴权、**批量 300 只/请求**、全市场 ≈19 请求 ≈12–20s）合成当日未完成 bar，经 `rate_limit.set_override()` **代理**注入 ⇒ 所有走 `get_pro()` 的代码（theme_ctx/stage/candidate/low_absorb/levels）**一行不改**即拿到当日数据。★ 三条硬约束：① **只兜底不覆盖**（官方当日有数据就原样返回，收盘后自动退场）；② 合成 bar **只加在 `daily_history.load_history` 返回值尾部**，不写 `_mem`/不落盘/不进回测；③ `amount` 单位 **千元**（=腾讯万元×10）、`vol` 手、字段位 `[47]`=涨停价。⚠️ 盘中 bar 与回测（收盘 bar）**不同源**，须在报告里如实标注。
47. **★ 「题材阶段」在盘中必须换源**：`stage` 的板块指数来自 `ths_daily`，而它的新鲜度闸门（`max_age_days=0`）盘中会把所有题材 fail-closed 全剔 —— 这正是「双轨」的根因。叠加层让 `ths_daily` 也能返回当日 bar（用成分股实时涨跌等权合成），并让 `resolve_theme`/`resolve_pinned` 的 `_freshness` 判为新鲜。⚠️ 盘前（<09:15）**不启用**叠加层：那时腾讯返回的是昨收，会把「昨日封板的票」误判成今日涨停。
48. **★ 盘中梯队只能取「最近一期」**：`ladder_<today>.json` 盘中不存在（`limit_up.engine` 的基准日 = 最近完成交易日）⇒ `engine.pick` 自动回退到 ≤ as_of 的最近一期并在产物里写明「落后 N 天」；当日情绪总览改用实时推算的涨停名单合成（`ladder_today_source = realtime`）。舆情侧反过来：当日 `news_<ISO>.jsonl` 是有的（09:00 已抓）。

49. **★ 定期清理只动「`.gitignore` 覆盖 + 可重建」的派生物**（2026-10-13 实测 2.1G→1.3G / 释放 809MB）：工具 `scripts/prune_cache.py`（**默认 dry-run**；`--artifacts` 治理 artifacts/）。**删除决议顺序固定**：`git check-ignore` 判定 → 查引用（纪律 24）→ 删 → **重跑** selftest/smoke + `engine.pick` 实跑比对。**禁删清单**：`reports/theme_pick_*.json` / `playbook_*.json` 及 `.fingerprint`、`reports/*.pre-rerun.bak`、`data/news/news_*.jsonl` + `.fingerprint`、`.archive/`（**设计如此**：`gen_scripts_index` 的 `SKIP_DIRS` 显式排除，不是垃圾）、`.pd-team*/`（专家团证据链）、`data/backtest/cache/portfolio_themes_40.pkl` + `.vintage`（带时点标记，纪律 16）、`plan_g_6.0_6.0_*.pkl`（定稿几何缓存）。★ **大体积但不宜擅删**：`data/news/backfill/`（438MB，重建耗 tushare 配额）、`data/daily/*.json`（49MB，零成本可重建 ⇒ 要清就清它）。⚠️ `.gitignore` 规则 `*.pre-*.json` **漏覆盖** `*.html.pre-rerun.bak` 与 `*.fingerprint.pre-rerun.bak` 两种后缀。
50. **★ 巡检常见误报（2026-10-13 已逐条核实，别再重复排查）**：① 7 个 0 字节文件 = 包 `__init__.py`；② `data/live/ALERTS.md` 由 `daily_guard` **按需生成**（无告警即不存在，属正常）；③ README 里的 `quant/backtest/common.py`、`scripts/strategy_health.py` 原文写着「**待办 / 未做**」⇒ 是计划而非死链；④「import 了不存在的 `config`/`engine`」是误报 —— 二者用 **PEP 420 隐式命名空间包**（无 `__init__.py`，与 `quant/`/`datahub/` 风格不一致，属待补项）；⑤ 3 处 `except:` 命中全是**注释与 HTML 字符串** ⇒ 实际零裸 except。★ 全仓 pyflakes **零 `undefined name`、零裸 except、零静默吞异常、零硬编码绝对路径**。★ 未决 P1：`scripts/` 仍有 **59 条**卫生告警且**无闸门看管**；README 记录的 **P1-1 策略失效监控**（分年 +67.76%→+37.48%→**+7.54%**，同源网格第一名 2026 已回吐 −19.63%）**仍**未做 —— 系统只答「今天买什么」，**不答「策略还灵不灵」**。

## 3. 交付约定

- ★★ **默认交付件 = `reports/pick-latest.html`**（`engine.pick` 产出；含可下单清单 + 挂单池/仓位 + 已知局限 + 免责 footer）。`reports/playbook-<date>.html` 保留为「同一份 theme_pick 结论的执行渲染」，**不是第二套推荐**。
- ★★ **推送口径（2026-10-13 用户指示「以后每次定时任务的推送也按这个表格格式推送吧」）**：推送正文 = **`engine.pick` 的 stdout 原样粘贴**，格式由代码产出、不靠人复述。列名/列序由 `MD_COLS` / `MD_ORDER_COLS` 锁死；免责 `DISCLAIMER` **内嵌表格末尾**（带表格就必然带上）。★ 铁律：**stdout 必须只有表格本体** —— 除表格外任何 `print` 都必须 `file=sys.stderr`（否则 `--print-only` 之类诊断行会跟着被推给用户）。9 条格式断言在 `selftest._pick_checks()`：AST 扫 stdout 纯度、两张表列名按序出现、**每张表内部竖线数一致**（不齐整表塌掉）、可下单标的不漏行、空结果写「（无）」、未绑定题材不得渲染成 `板块处于「」`。**补充说明（结算进度、ALERT_NEEDED 等）一律放在表格之后。**
- 报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，**必须带「已知局限」** + 「不构成投资建议」footer；**复用** `build_portfolio_report.CSS/_svg`（`engine/pick.py` 用自闭环 CSS，故有 `selftest._pick_checks` 证明「用到的 class 都有定义」）。
- **对用户交「动作清单」**（买什么 / 什么价 / 止损止盈在哪 / 买多少 / 什么情况不买）→ 现在由 `engine.pick` 直接给出（内部复用 `build_playbook.build_orders`/`env_gate`/`compute_budget`）。
- ★ **实盘台账**（`build_sample_ledger.py` → `build_sample_report.py`）：**只读聚合**；基线 `plangeom_*.json`（判据 `per_theme==1 ∧ max_pos==20 ∧ 无 plan_per_theme`）。⚠️ 未取价时穿透数记 `None` 而非 0。
- ★ **盘中实时推荐**（`live_today.py`）：买区**带容差**（`px ≤ 上沿×1.005` 仍算「在买区·可低吸」）⇒ **必须同报实际价与上下沿**；单次快照不可当「今日结论」。
- `--capital 0`（默认）= 不考虑本金 ⇒ `orders.rows[].w_pct` **恒为 0**，并发判据在 `budget` 块。**必须说明「按止损距离升序取前 `keep_n` 只，其余标『超并发上限·放弃』」。**
- 出报告前 `check_freshness.py`；交付前 `present_files`；改模块后 `selftest.py`（**936 项**）+ `smoke.py --date <date>`（**32 项**）+ `gen_scripts_index.py --check`。
- 计划书带「交付件溯源」块（`input_fingerprint`/`delivered_at`/`restatements`）；**重写次数 > 0 且用户已按早先那版下过单 ⇒ 以早先那版为准。**
- ⚠️ `resolve_trade_date()` 返回元组 ⇒ 必须解包或 `[0]`。⚠️ 用「`generated_at` 早于今天」判「基准日未推进」**会被旁路** ⇒ 用**「基准日是否推进」本身**。
- ★ `latest_trade_date()` 已在当日未收盘时回退上一交易日（09:00 跑 = 上一交易日）。★ **「基准日 ≈ 昨日」是假设**（长假后不成立）⇒ `build_live_report.py` 必须**现算 `_gap_info()`**。
- **★ 定时任务**：主流水线 `e4f5a7e4`（每交易日 09:00，选股出口已统一为 `engine.pick`；必跑步骤名 `limit_up / pick / playbook / settle / snapshot / smoke`）；看门狗 `5ad33aa8`（11:00，只读）。

# quant-dragon 项目记忆（长期）

> **只放「跨会话必须记住、否则会重复踩坑」的硬规则，每条 1~2 行。**
> 详细依据 / 推导 / 事故取证 / 脚本地图 / **本文件历次压缩前全文** → 同目录 `FINDINGS.md`
> （**§A 结论锚点 / §B 脚本地图 / §C 2026-10-05 全文 / §D 2026-10-09 全文 / §E 2026-10-11 全文**）；日常流水 → `YYYY-MM-DD.md`。
> **★ 改任何配置 / 几何 / 仓位前，先看 `FINDINGS.md`。**

## 1. 运行环境（硬性）

- 数据 / 回测脚本**必须写全 `E:/anaconda3/python.exe`**（托管 Python 的 pandas 被应用控制策略拦截，**重装无效**；bash 裸 `python` 命中托管版）。
- 长任务日志写**项目内**（`logs/automation/*.log`），不用 `/tmp`；>2 分钟用后台，**不套 `| tail -n`**（憋输出）；`nohup &` 会被轮次结束回收 ⇒ 前台 + `timeout`。

## 2. 设计纪律（每条完整上下文见 `FINDINGS.md`）

1. **fail-closed**：题材不在启动 / 发酵期 → 不给买入推荐。
2. **可下单闸门 = 风险预算**（止损 ≤ `MAX_RISK_PCT` 30% ∧ 止盈 ≥ `MIN_REWARD_PCT` 10%），**不是盈亏比**；`rr_ratio` 只展示、**不得作排序键**。
3. **无未来函数**；「已知局限」章节必须如实写。
4. 回测结论都要过**可交易性约束**，理想口径只作上界。
5. 抽样只用 `quant.screen.sampling.stable_sample()`；禁 `list(set)[:k]`（哈希每进程随机化）。
6. **排序不得用未验证打分**（按分数 Top-N 实测**负增量**）⇒ 线上确定性抽样，`candidate_score` 只作解释标签。**分数可展示，不可用来选。**
7. `sort`/`sorted` key 可能并列时**必须带唯一确定 tiebreak**（`ts_code` ✅ / `id()`、`hash()` ❌）。验收：`PYTHONHASHSEED=1` 与 `=999` 各跑一次逐位一致（同进程重跑测不出）。
8. **止损不是默认风控**；任何止损设计须**先回测证明正增量**。⚠️ `stop_atr_mult=None` **回退 6×ATR** ⇒ `None` ≠ 不设止损（**只有 ≤0 才是**）。★ 同类参数方向**随池变号**（见纪律 44）。
9. 改过分类器 / 筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。
10. **落盘派生物必须带「口径指纹」**，指纹含**全部会改内容的开关**；命中要**比对指纹**，不得只看「文件存在 + 条数相等」。
11. **回测与线上共用常量必须同源引用**（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`）。
12. **口径变更必须重跑全部比较对象**，结论连着口径一起报。
13. **`--date` 不许硬编码；出报告前必须过新鲜度门**（`resolve_trade_date()`；不过则退出码 3）。修法顺序不可颠倒：`limit_up.engine` → `theme_pick` → `build_playbook`。
14. **★ 消息驱动选股（用户初衷）**：`theme_map.build_map` → `theme_pick.resolve_themes`（ladder ∪ 消息，**消息优先**）→ `candidate.screen`（**仍是纯量价**）→ `levels`。**消息只做题材发现，能否买一律走量价闸门**；`strong_relax` **默认 False**（须显式 `--strong-relax`；样本外 A/B 4 正 2 负 ⇒ 无统计证据）。硬点：政策工具词**必须短语化**；题材名**必须过白名单 `THS_VERIFIED`**（写错**不报错**、静默作废）+ `THEME_ALIAS` 归一；`pro.news()` 滚动窗口不可回补（走 `pro.major_news`）；`EXPECTATION_WORDS` ∧ 未命中 `POLICY_SETTLED` ⇒ 剔除。⚠️ `kpl_list` **结算最慢且事后回填** ⇒ 跨日对比先确认同一口径。
15. **★ 交付件口径自洽必须机器校验**：`scripts/smoke.py`（端到端断言 + 离线重算 `build_orders` 逐位比对）。
16. **★ 执行假设必须显式检验**（`scripts/backtest_exec_reality.py` V0~V4）；缺省口径机制上成立时表述为「**收益来源被定位**」而非「偏乐观」。
17. **★ 无人值守任务必须有心跳与失败告警**：`scripts/daily_guard.py`（`--begin` / `--step ok|fail|skip` / `--check`，退出码 1 = 需告警）。**软依赖失败记 `skip` 不记 `fail`**。⚠️ `--check` 有盲区（整体没跑就无人调用）⇒ 看门狗 `--watchdog`（自动化 `5ad33aa8`，每交易日 11:00）。Agent Mail **邮箱未开通** ⇒ **邮件不可用，回复即有效告警通道**。
18. **★ 回测 universe 无 PIT**（`ths_member` 无 in/out_date）⇒ **绝对收益一律降级为相对结论**。改 plan / 缓存内容必须同时改指纹（`PLAN_SCHEMA` +1）。
19. **★ 不得以「口径更自洽」为由改动止盈 / 止损基准价或买卖点几何** ⇒ **参数化默认值即定稿值**，偏离须先回测证明正增量。
20. **★「优化」必须交代代价**，不能只报最好的一头（`Spearman(跳空依赖度, 收益) = −0.779`）。
21. **★ 环境 / 基准类判据缺数据必须 fail-closed**（`env_missing` + `ENV_STALE_MAX_DAYS=15`）。验收法：`gate.checks` 条目数变化即判据集变了。
22. **★ 报告结论数字必须从产物现算**（取不到显示「—」，**绝不回退旧数字**）；输入文件选择**不得用 `st_mtime`**；排序**不得依赖上游行序**。
23. **★ 仓库根目录不放可执行脚本；不写「就地补丁脚本」**。回测缓存走 `quant/backtest/cache.py`；清理走 `scripts/prune_cache.py`（默认 dry-run）。★ **别顺手清掉** `*.pre-rerun.bak.json` 与 `artifacts/`。
24. **★「每题材挂几只」是策略参数，须与回测定稿同源**：默认**每题材 1 只**、池取**低吸路径**（＝回测 `la_check` 宇宙，强势股须 `--include-strong`）。**顺序必须「先过入场过滤、再抽样」**。⚠️ 回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**（方向更保守）。
25. **★ 已交付派生物不许被重跑静默改写**：`datahub/freeze.py`，sidecar `<artifact>.fingerprint`，封存判据 `artifact_date < today`；跨日重写默认**拒绝并保留旧文件** + 记 `data/freeze/conflicts.jsonl`。⚠️ sidecar 后缀**绝不能以 `.json`/`.jsonl` 结尾**；**逃生阀 `--force-refreeze`（记 `forced`）**仅用于修正**从未交付过**的坏产物。
26. **★ 删已入库报告 / 产物前必须查引用**（`grep -rl <文件名> --include=*.py` + `README.md`）；`reports/theme_pick_*.json` / `playbook_*.json` 连同 `.fingerprint` **一律不得删**。
27. **★ 测试里的日期也必须动态取**：凡与 `datetime.now()` 比较，**两侧必须取自同一时钟**（否则隔天必然误报 FAIL）。
28. **★「冻结」有两种**：`frozen_write_json`（整文件哈希，一次性派生物）vs `frozen_write_jsonl_locked`（**按主键分片**，推进型如 `settlement.jsonl`）—— 推进型用整文件哈希 = **永远停在第一次那天**。⚠️ **无 `closed` 行时不落键**；`facts` 键不在主键里会静默失效 ⇒ 直接抛 `ValueError`。
29. **★「文件存在 + 能解析 + 字段齐全」≠「内容有效」** ⇒ 内容级闸门 `scripts/check_data.py --upstream-only`（退出码 1 = 有问题）。分工：内容归它、存在性归 `daily_guard`/`check_freshness`、跨模块一致性归 `smoke.py`。⚠️ **news 文件名是 ISO**（`news_2026-09-30.jsonl`）、其余 8 位；排除 `.fingerprint`/`.pre-rerun.bak`；`data/stages/stage_<date>.json` **非每日产出**。★ 同族实例：结算记录 `data_end` 落后于最新交易日、或全部 `no_data`（结算时刻早于行情发布）—— 实测 `20261008` 那条即此例，**任何存在性闸门都放行**；健康判据在 `build_sample_ledger.py`。
30. **★ 冻结覆盖 10 类，「体检名单」必须与「产出方接线」同时改**。⚠️ `date_of()` 取**最后一个 8 位数字组**；**同一常量只允许一份**；`.json` 产物**必须用 json 版哈希**（text 版含 `generated_at` ⇒ 每天误报漂移）。
31. **★ 策略冻结期：零实盘样本下不许再调策略参数**（`SAMPLE_TARGET = 20`）。❌ 不改选股规则 / **几何**（`6.0/6.0/120` 定稿）/ 池只数 / 仓位档 / 题材阈值；✅ 允许修 bug、校验告警、补文档、**口径对齐（不改数值）**、新增**信息类**指标。进度由 `daily_guard --check` 每日输出。
32. **★ 静态 / 冻结件里不得嵌入「会随运行增长的计数」** ⇒ 断言**只锁单调性或结构，不得锁「与现算相等」**。**闸门自己也要被审计** —— 每次「全绿」都要问「它在测真东西吗」。
33. **★ 机械生成物（清单 / 索引）必须接入必跑闸门**，否则等于不存在。改完代码**必须重跑** `scripts/gen_scripts_index.py`（`--check` 已并入 `daily_guard` 判据 E）。⚠️ 生成物头部**别放「生成日」**。
34. **★ 交易日历窗口起点不得硬编码年份**（固定起点 + `end_date=today` + 取 `[-1]` ⇒ 跨年**静默返回固定旧日期**）；窗口须随 `--date` 移动并断言落在 `<today` 且 `>=today-15d`。同类：**「豁免」必须写成清单，不得用 `continue` 静默跳过**。
35. **★ 运维日志区分来源、断言限范围、降级留痕**：① 测试噪音不得写进生产告警通道（`freeze.py` 按「是否在仓库内」路由 → 生产 `conflicts.jsonl` vs 测试 `conflicts-selftest.log`，记录带 `origin`）。② `selftest` 的「写法禁令」**只锁代码**：断言前先 `_stripped()` 去注释/docstring，否则**修正说明注释**会把旧写法带回来 ⇒ **误报**。③ **兜底不得只 `pass`**：降级须 stderr 告警 + 计数。④ 闸门**接得进哪里**比有没有更关键（并入 `daily_guard --check` 即白拿「必跑 + 看门狗保护」）。
36. **★ 闸门自身三项必查：输入范围、可证伪性、封条有没有读的人**（R7）。① 输入范围必须显式界定（`gen_scripts_index.py` 的 `SKIP_DIRS` 漏 `artifacts/` ⇒ 假红 + 新克隆必然红）。② 可证伪性要真去试（注入假数据看会不会红）。③ **封条必须有读取方**（`settlement.jsonl` 曾只写不读 ⇒ `freeze --check` 与判据 D 都扫不到）。
37. **★ 用 `grep` 断言行不可靠，行尾截断会造「假发现」**（多行调用把 `timeout=` 甩到下一行 ⇒ 会得出**相反**结论）。**「有没有某个参数」一律走 AST**；报告里**必须记录被推翻的怀疑**。
38. **★ 报告复用共享 CSS 时类名写错 = 静默无样式**（闸门 `selftest._report_css_checks()`）。★ 判据提取**必须同时命中 `.cls{` 和 f-string 转义后的 `.cls{{`**（漏后者造**假红**）。扫描范围显式界定；豁免与排除**一律写成清单** + 「清单未陈旧」断言。⚠️ 改共享 CSS **只影响重建后的报告**。
39. **★ 用 OOS 检验「持有期」类维度时，OOS 窗口必须 ≥ 持有期本身**（窗口装不下一个完整持有轮次 ⇒ **长期限被结构性低估**；实测仅换切窗，最优期限 10→120 翻转、冠军分位 57.8%→8.9%）。⚠️ **协议 A（单次留出）只由 `--is-days` 决定 ⇒ 跨产物必然相同**，不得做表格列横向比较。
40. **★ MCP 层「已授权」≠ 业务 API 可用**：PandaData 实测 `auth_status` 报 `ok:true`，而**全部 `get_*` 业务接口**返回 `200103 API访问权限不足`（套餐/接口权限，**非**连接问题，重连无效）⇒ **业务探针失败即判数据源不可用**；依赖它的专家团会诊按**失败关闭**只报阻塞、**不出结论**（成员 `claims=0`，零伪造；`final_allowed=false`）。
41. **★ 风险预算闸门（`feasible`）是「有效但昂贵的风控工具」，不是收益增强器** —— 单笔维度有效（过闸门胜率 57.9%/中位 +12.94% vs 未过 47.9%/−3.42%，分年 3/3 同向），**组合维度反而更差**（+61.13% < 全量 +109.55%，但回撤 23.56% ≪ 44.46%）。机制：**不是减少止损次数而是缩短止损距离** ⇒ 砍掉的是「慢刀」。**必须写明这条代价**（纪律 20），**不得**把「过闸门」说成「更优/优选」。冻结期内不动闸门常量。脚本 `scripts/backtest_feasible_gate.py`。
42. **★「还原日内路径」对本系统零收益 —— 日线 OHLC 对离场判定已足够精确**（2026-10-11）：同日双向触发（`ll≤stop` ∧ `hh≥tp`）需当日振幅 ≥ **12×ATR**，定稿几何下 7242 条 plan **0 例**（上界 0 ⇒ 真实必 0）⇒ **不要再为「日内路径」引入分钟线**。★ 真正的口径敏感点是**跳空**（真实离场 `tp_gap` 13.9% + `stop_gap` 2.8% = **16.7%** 由跳空决定）。
43. **★「信号价」≠「可执行价」**（2026-10-11）：含「形态确认」的信号，成交价一律取**确认完成时点**价（`intraday.calibrate` 取回踩 bar 的 `low` ⇒ 隐含未来函数）；仅此一处差别就让结论**由 −0.93% 翻转为 +0.26%（符号反转）**。★ 附带：`intraday.py` 日内择时**无证据改善建仓成本**（可执行口径买贵约 0.3%）。
44. **★「跳空」两面性，且「买入端」符号随池反转**（2026-10-11）：① **买入端穿透（接飞刀，`open < buy_low`）**在**定稿池**（`per_theme=1`）占成交 **32%**、均值 **+27.64% / 胜率 86.7%**（正常成交仅 +6.36% / 55.1%）⇒ **定稿池收益主力**；**全成交池**（9999）占 2.7% 却是 **−0.40%** ⇒ **符号随池反转**（同纪律 8）。⚠️ **报穿透率必须连着池一起报**。② **卖出端跳空**（`tp_gap`/`stop_gap`）是**稳定净正贡献**（`tp_gap` 比 `tp` 多赚 3.15pp 定稿 / 5.66pp 宽松，笔数远多于 `stop_gap`）⇒ **跳空是收益来源，不要规避**。工具：`simulate` 的 `cfg["record_detail"]`（默认 False ⇒ 逐位不变）。

## 3. 交付约定

- 报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，**必须带「已知局限」章节** + 「不构成投资建议」footer；脚本**复用** `build_portfolio_report.CSS/_svg`。
- **对用户交「动作清单」**（买什么 / 什么价 / 止损止盈在哪 / 买多少 / 什么情况不买）→ `scripts/build_playbook.py` → `reports/playbook-<date>.html`。
- ★ **实盘台账 / 冻结期进度**（`scripts/build_sample_ledger.py` → `data/live/sample_ledger.json` → `scripts/build_sample_report.py` → `reports/sample-ledger-<date>.html`）：**只读聚合**，不重造已存在的 `settle_playbook` 闭环。基线取 `plangeom_*.json`（判据 `per_theme==1 ∧ max_pos==20 ∧ 无 plan_per_theme`，**只看 `per_theme==1` 会静默选中 pt3 实验**）。⚠️ 未取价（`--no-quote`）时穿透数记 `None` 而非 0。
- ★ **盘中实时推荐**（`scripts/live_today.py` → `reports/live-action-<date>.html`）：买区判定**带容差**（`live_today.py:175-188`）—— `px < 下沿×0.985` ⇒ 跌破·放弃；`px ≤ 上沿×1.005` ⇒ **仍算「在买区·可低吸」**；`≤ 上沿×1.03` ⇒ 等回踩；`> ×1.03` ⇒ 远离。⇒ **汇报必须同时给出实际价与买区上下沿**。⚠️ 单次快照不可当「今日结论」（同日 6 次快照「在买区」只数 4→5→5→6→3→4），必须报抓取时刻。
- `--capital 0`（默认）= **不考虑本金**。⚠️ 此时 `orders.rows[].w_pct` **恒为 0**；并发上限判据在 `budget` 块（`over_max_pos`/`keep_n`/`keep_codes`/`drop_codes`）。**汇报必须说明「按止损距离升序取前 `budget.keep_n` 只，其余标『超并发上限·放弃』」。**
- 出报告前跑 `check_freshness.py`；交付前 `present_files`；改模块后跑 `selftest.py`（**755 项**）+ `smoke.py --date <date>`（**32 项**）+ `gen_scripts_index.py --check`。
- 计划书带「交付件溯源」块：`input_fingerprint` / `delivered_at`（**首次**交付）/ `restatements`。**重写次数 > 0 且用户已按早先那版下过单 ⇒ 以早先那版为准。**
- ⚠️ `resolve_trade_date()` 返回元组 `(date, 来源说明)` ⇒ 必须解包或 `[0]`（曾把元组拼进文件名 ⇒ 天天产生垃圾文件）。
- ⚠️ **跳过判据的坑**：用「playbook 的 `generated_at` 早于今天 00:00」判「基准日未推进」**会被旁路**（别的进程当天重跑过即失效）⇒ 更稳的判据是**「基准日是否推进」本身**。
- ★ **调度时点 vs 基准日（2026-10-08 暴露 / 已修）**：`latest_trade_date()` 曾用 `opens[-1]` ⇒ 交易日 09:00 返回「今天」⇒ 涨停表必然 0 行 ⇒ `limit_up` fail、下游 skip、**结构性假告警**。**现已在当日未收盘时回退上一交易日（09:00 跑 = 上一交易日）**。⚠️ 旧口径写下的 0 行伪 `ladder_<当天>.json` 已封存 ⇒ 重算被 `freeze` 拒绝 ⇒ 用 `--force-refreeze` 修正。
- ★ **「基准日 ≈ 昨日」是假设，不是事实**：长假后首日不成立（实测 20261008 基准日 20260930）⇒ `build_live_report.py` 必须**现算 `_gap_info()` 间隔**并显式标注。同理 `calendar_risk()` 以**运行时刻**为基准 ⇒ 文案不得写成「下一交易日 = <今天>」。
- **★ 定时任务**：主流水线 `e4f5a7e4`（每交易日 09:00）；看门狗 `5ad33aa8`（每交易日 11:00，只读）。

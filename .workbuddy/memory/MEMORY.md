# quant-dragon 项目记忆（长期）

> **定位：只放「跨会话必须记住、否则会重复踩坑」的硬规则，每条 1~3 行。**
> 详细依据 / 推导 / 事故取证 / 脚本地图 → 同目录 `FINDINGS.md`（**§A 结论锚点 / §B 脚本地图 /
> §C 本文件 2026-10-05 压缩前全文**）；日常流水 → `YYYY-MM-DD.md`。
> **★ 改任何配置 / 几何 / 仓位前，先看 `FINDINGS.md`。**

## 1. 运行环境（硬性）

- 数据 / 回测脚本**必须写全 `E:/anaconda3/python.exe`**（托管 Python 的 pandas 被 Windows 应用控制策略拦截，**重装无效**；bash 裸 `python` 命中托管版）。
- 长任务日志写**项目内**（`data/backtest/*.log`），不用 `/tmp`；>2 分钟用后台，**不要套 `| tail -n`**（憋输出）；`nohup &` 会被轮次结束回收 ⇒ 前台 + `timeout` 分块。

## 2. 设计纪律（每条完整上下文见 `FINDINGS.md` §C）

1. **fail-closed**：题材不在启动 / 发酵期 → 不给买入推荐。
2. **可下单闸门 = 风险预算**（止损距离 ≤ `MAX_RISK_PCT` 30% ∧ 止盈距离 ≥ `MIN_REWARD_PCT` 10%），**不是盈亏比**；旧 `rr_ratio>=2.0` 已废弃，`rr_ratio` 只作展示、**不得作排序键**。
3. **无未来函数**；「已知局限」章节必须如实写。4. 回测结论都要过**可交易性约束**，理想口径只作上界。
5. 抽样只用 `quant.screen.sampling.stable_sample()`（全项目唯一实现）；禁 `list(set)[:k]`（哈希每进程随机化）。
6. **排序不得用未验证打分**（按分数 Top-N 实测**负增量**）⇒ 线上确定性抽样，`candidate_score` 只作解释标签。**分数可展示，不可用来选。**
7. `sort` / `sorted` key 可能并列时**必须带唯一确定 tiebreak**（`ts_code` ✅ / `id()`、`hash()` ❌）。验收：`PYTHONHASHSEED=1` 与 `=999` 各跑一次逐位一致（**同进程重跑测不出来**）。
8. **止损不是默认风控**；任何止损设计须**先回测证明正增量**。⚠️ `stop_atr_mult=None` **回退默认 6×ATR** ⇒ `None` ≠ 不设止损（**只有 ≤0 才是**）。
9. 改过分类器 / 筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。
10. **落盘派生物必须带「口径指纹」**，指纹须含**全部会改变内容的开关**；命中要**比对指纹**，不得只看「文件存在 + 条数相等」。
11. **回测与线上共用常量必须同源引用**（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`；`compute_levels` 双方共用）。
12. **口径变更必须重跑全部比较对象**，结论连着口径一起报（不要把「某口径下最好」写成「最好」）。
13. **`--date` 不许硬编码；出报告前必须过新鲜度门**。统一走 `config.settings.resolve_trade_date()`；不过则退出码 3。过期修法顺序**不可颠倒**：`limit_up.engine` → `theme_pick` → `build_playbook`。
14. **★ 消息驱动选股（用户初衷）**：链路 `theme_map.build_map` → `theme_pick.resolve_themes`（ladder ∪ 消息，**消息优先**）→ `candidate.screen`（**仍是纯量价**）→ `levels`。**定稿分层：消息只做题材发现，能否买一律走量价闸门**；`strong_relax` **默认 False**（放行须显式 `--strong-relax`，标注「未经验证的激进路径」；依据：样本外 A/B **4 正 2 负、无单调性 ⇒ 无统计证据**）。其他硬点：政策工具词**必须短语化**；跨源去重 `_dedup_key`；题材名**必须过白名单 `THS_VERIFIED`**（写错**不报错**、静默作废）+ `THEME_ALIAS` 归一化；`pro.news()` **滚动窗口不可回补**，回补走 `pro.major_news`（**必须带时间后缀**，纯日期静默返 0 行）；回补 `category` **不得一律标 `policy`**；`EXPECTATION_WORDS` ∧ 未命中 `POLICY_SETTLED` ⇒ 剔除；`DOMAIN_MAP` 触发词须排除「常规操作」（每日逆回购 ≠ 货币宽松）。⚠️ `kpl_list` **题材标签结算最慢且事后回填** ⇒ **跨日对比前先确认两支梯队是同一结算口径**。
15. **★ 交付件口径自洽必须机器校验**：`scripts/smoke.py`（冻结产物端到端断言 + 离线重算 `build_orders` 逐位比对）。
16. **★ 执行假设必须显式检验**，分清「我算错了」与「我依赖什么」：`scripts/backtest_exec_reality.py`（V0~V4）。缺省口径若机制上成立，表述为「**收益来源被定位**」而非「偏乐观」。
17. **★ 无人值守任务必须有心跳与失败告警**（判据是「每步是否被**显式登记**为 ok」，**不是**「文件是否存在」）：`scripts/daily_guard.py`（`--begin` / `--step ok|fail|skip` / `--check`，退出码 1 = 需告警）。**软依赖失败记 `skip` 不记 `fail`**；上游失败后下游也要**显式记 `skip`**，不许留空。⚠️ **`--check` 有致命盲区**（主流水线整体没跑就无人调用）⇒ 另有独立看门狗 `--watchdog`（自动化 `5ad33aa8`，每交易日 11:00，只读心跳最后活动时间、判「**工作日但今天没更新**」，写 `data/live/watchdog.json`，**绝不写回 heartbeat**）；判据用**日期**不用小时数、用 weekday(Mon~Fri) 不用交易日历。Agent Mail **连接器连通但邮箱本体未开通** ⇒ **邮件不可用**，**回复即有效告警通道**。
18. **★ 回测 universe 无 PIT**（`ths_member` 无 in_date / out_date）⇒ **绝对收益一律降级为相对结论**，对外数字必须带免责。**改 plan / 缓存内容必须同时改指纹**（`backtest_plan_portfolio.PLAN_SCHEMA` +1）。
19. **★ 不得以「口径更自洽」为由改动止盈 / 止损基准价或买卖点几何** ⇒ **参数化默认值即定稿值**，偏离须先回测证明正增量。
20. **★ 「优化」必须交代代价，不能只报最好的一头**（`Spearman(跳空依赖度, 收益) = −0.779`）。
21. **★ 环境 / 基准类判据缺数据必须 fail-closed**，不得静默落到最宽松档（`env_missing` + `ENV_STALE_MAX_DAYS=15`）。**验收法：`gate.checks` 条目数变化即判据集变了。**
22. **★ 报告正文结论数字必须从产物现算，不得硬编码**（取不到显示「—」，**绝不回退旧数字**）；**输入文件选择不得用 `st_mtime`**；**排序不得依赖上游行序**。
23. **★ 仓库根目录不放可执行脚本；不写「就地补丁脚本」** ⇒ 同类需求直接改正式文件。回测缓存走 `quant/backtest/cache.py`（**失败不静默**）；清理走 `scripts/prune_cache.py`（**默认 dry-run**）。★ **别顺手清掉** `*.pre-rerun.bak.json` 与 `artifacts/`。
24. **★ 「每题材挂几只」是策略参数，必须与回测定稿同源**：默认**每题材 1 只**、池取**低吸路径**（＝回测 `la_check` 宇宙，强势股须 `--include-strong`）。**顺序必须「先过完入场过滤、再抽样」**。⚠️ 残余差异：回测 `build_plans` 不看风险收益闸门 ⇒ 线上订单**更少**（方向更保守）。
25. **★ 已交付的派生物不许被重跑静默改写（输入也要冻结）**：`datahub/freeze.py`，sidecar `<artifact>.fingerprint`，封存判据 `artifact_date < today`（**刻意不用**「早于最近交易日」，长假会误判）；跨日重写默认**拒绝并保留旧文件** + 记 `data/freeze/conflicts.jsonl`。⚠️ **sidecar 后缀绝不能以 `.json`/`.jsonl` 结尾**；「已封存 + 内容一致」分支**必须补封**。
26. **★ 删已入库的报告 / 产物前必须查引用**（`grep -rl <文件名> --include=*.py` + 查 `README.md`）；`reports/theme_pick_*.json` / `playbook_*.json` 连同 `.fingerprint` **一律不得删**。
27. **★ 测试里的日期也必须动态取**：凡与 `datetime.now()` 比较的测试，**两侧必须取自同一个时钟**（否则隔天必然误报 FAIL）。
28. **★ 「冻结」有两种，别混用**：`frozen_write_json`（整文件哈希，适合一次生成不再变的派生物）vs `frozen_write_jsonl_locked`（**按主键分片**锁定，适合 `settlement.jsonl` 这类推进型产物）—— 对推进型用整文件哈希 = **永远停在第一次跑的那天**。⚠️ **无 `closed` 行时不落键**（空集哈希 = 自锁死）；`facts` 键不在 `rows` 主键里会**静默失效** ⇒ 直接抛 `ValueError`。
29. **★ 「文件存在 + 能解析 + 字段齐全」≠「内容有效」** ⇒ 内容级闸门 `scripts/check_data.py --upstream-only`（退出码 1 = 有问题）。分工：内容归它、「文件在不在」归 `daily_guard` / `check_freshness`、跨模块一致性归 `smoke.py`。⚠️ **news 文件名是 ISO**（`news_2026-09-30.jsonl`）、其余 8 位；必须排除 `.fingerprint` / `.pre-rerun.bak`；`data/stages/stage_<date>.json` **非每日产出**，无文件属正常。
30. **★ 冻结覆盖 10 类，「体检名单」必须与「产出方接线」同时改**（否则新产物无指纹 = 没保护）。⚠️ `date_of()` 必须取**最后一个 8 位数字组**；**同一常量只允许一份**（曾重复定义、后者静默覆盖前者）；`.json` 产物**必须用 json 版哈希**（text 版含 `generated_at` ⇒ 每天误报漂移）。
31. **★ 策略冻结期：零实盘样本下不许再调策略参数**（`SAMPLE_TARGET = 20`，人工风险偏好不是拟合参数）。❌ 不许改选股规则 / **几何**（`6.0/6.0/120` 是定稿值）/ 池只数 / 仓位档 / 题材阈值；✅ 允许修 bug、加校验告警、补文档、**口径对齐（不改数值）**、新增**信息类**指标。进度由 `daily_guard --check` 每日输出（按 `details[].status=="closed"` **逐条**计数，读不到记 0，fail-closed）。
32. **★ 静态交付件 / 冻结件里不得嵌入「会随运行增长的计数」** ⇒ 断言**只能锁单调性或结构，不得锁「与现算相等」**。反例（2026-10-06 实测）：R5 报告把「心跳 1 次」写进 HTML，`selftest` 又断言「与 `heartbeat.jsonl` 现算一致」⇒ 心跳涨到 3 次后**必然红**（假红比没红更危险：训练人「红是正常的」）。**闸门自己也要被审计** —— 每次「全绿」都要问一句「它在测真东西吗」。
33. **★ 机械生成物（清单 / 索引）必须接入必跑闸门**，否则等于不存在。`scripts/README.md` 是「代码结构 + 文档收录」的**纯函数** ⇒ **任何一次改动都可能让它失效**（新增脚本、甚至只是新增一处跨文件引用都会翻转某行）⇒ 改完代码**必须重跑** `scripts/gen_scripts_index.py`，且 `--check` 应登记进 `daily_guard`。⚠️ 生成物头部**别放「生成日」**（`_norm()` 靠正则抹掉才能比较，属「能抹掉≠应存在」）。
34. **★ 交易日历窗口起点不得硬编码年份**（`trade_cal(start_date="20260101")`）：固定起点 + `end_date=today` + 取 `[-1]` ⇒ 跨年后**静默返回一个固定的旧日期**（比返空更隐蔽）。窗口须随 `--date` 移动，并断言结果落在 `<today` 且 `>=today-15d`。同类：**「豁免」必须写成清单，不得用 `continue` 静默跳过**（`selftest` 对 `--start` 的跳过 ⇒ 「硬编码日期已清零」的口径被夸大，实测 `--start` 族 12 处仍存）。
35. **★ 运维日志要区分来源、断言要限范围、降级要留痕**。① 测试噪音不得写进生产告警通道：`datahub/freeze.py` 按「产物是否在仓库内」路由 → 生产 `conflicts.jsonl` vs 测试 `conflicts-selftest.log`（**记录带 `origin`**；测试日志刻意用 `.log` 后缀以逃避 `_norm` 的 JSON 清理）。② **`selftest` 的「写法禁令」只锁代码**：断言前先 `_stripped()` 去注释/docstring，否则「此处已改成 X」这类**修正说明注释**会把旧写法原样带回来 ⇒ **误报**（曾 3 处）。③ **兜底路径不得只 `pass`**：`except` 内的降级须 stderr 告警 + `_FALLBACKS[...]` 计数，否则口径降级事后无法归因（纪律 12）。④ **闸门接得进哪里比有没有闸门更关键**：清单校验**不新增流水线步骤**（那要改应用侧提示词），而是并进 `daily_guard --check` 判据 E，白拿「必跑 + 看门狗保护」。
36. **★ 闸门自身有三项必查：输入范围、可证伪性、封条有没有读的人**（R7，2026-10-06）。① **输入范围必须显式界定**：`scripts/gen_scripts_index.py` 的 `SKIP_DIRS` 漏了 `artifacts/`（gitignore 的临时目录）⇒ 在里面放一个 `.py` 就让 `--check` 退 3、`daily_guard` 报 `ALERT_NEEDED=1`（**假红**，纪律 32）；更糟的是 `artifacts/` 不入库 ⇒ **同一提交在新克隆上必然红**（不可复现）。② **可证伪性要真去试**：注入一行假数据，看闸门会不会红（实测 `--check` 退 3、判据 E 报「[清单陈旧]」并写 `ALERTS.md`）。③ **封条必须有读取方**：`data/live/settlement.jsonl` 有分片锁定**写入**，但既不匹配 `data/live/live_*.json` 也没单列进 `DEFAULT_TARGETS` ⇒ `freeze --check` 与 `daily_guard` 判据 D（同一个 `check()`）**都扫不到**，「30 产物全封存/漂移 0」不含它。
37. **★ 用 `grep` 断言行不可靠，行尾截断会造出「假发现」**：多行函数调用会把 `timeout=` / `encoding=` 甩到下一行，只读命中行会得出**相反**结论（R7 实测：一度断言「4 处 `subprocess` 无超时」，AST 逐调用核查后 **= 0 处**）。同理被推翻的还有「`SKIP_MARKERS` 的 `bak` 会误伤 `backtest_*`」（`bak` ⊄ `backtest`，且 `p.name` 不含目录名）。**结论：涉及「有没有某个参数」的判断一律走 AST**；报告里**必须记录被推翻的怀疑**，否则读者会以为「没写的就没查过」。
38. **★ 报告复用共享 CSS 时，类名写错 = 静默无样式**（浏览器不报错、页面照常打开，肉眼看不出来）。闸门 = `selftest._report_css_checks()`。★ **判据提取必须同时命中 `.cls{` 和 f-string 里转义后的 `.cls{{`** —— 漏了后者会造**假红**（实测第一版报 7 条违规**全是假的**：`build_main_path_report` / `build_news_backtest_report` 把额外 CSS 内联追加在 `<style>{CSS}` 之后）⇒ **那时该修的是闸门、不是报告**。扫描范围必须显式界定（只扫 `scripts/*.py` 顶层、只算 `class="..."` 字面量含 `{}` 者跳过、只查「导入共享 CSS」的脚本）；豁免与排除**一律写成清单** + 「清单未陈旧」断言（纪律 34）。⚠️ 改共享 CSS **只会影响重建后的报告**，已交付的旧 HTML 保持旧样式。
39. **★ 用样本外检验「持有期」这类维度时，OOS 窗口必须 ≥ 持有期本身**：窗口装不下一个完整持有轮次时，窗口收益被未平仓持仓的市值波动主导 ⇒ **长期限被结构性低估**。实测同一份 276 组合网格、同一资金曲线，仅换切窗：OOS 63 日的「各窗最优期限」= `10→120→10→10→120→10`（似乎支持短标签），OOS 189 日 = `120→120`，冠军 OOS 分位 57.8% → 21.1% → 8.9%。⚠️ 配套：**协议 A（单次留出）只由 `--is-days` 决定、与 `--oos-days` 无关 ⇒ 跨产物必然相同**，不得做成表格列横向比较（须单独陈述 + 自检告警）。

## 3. 交付约定

- 报告：自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，**必须带「已知局限」章节** + 「不构成投资建议」footer；脚本**复用** `build_portfolio_report.CSS/_svg`。
- **对用户交「动作清单」**（买什么 / 什么价 / 止损止盈在哪 / 买多少 / 什么情况不买）→ `scripts/build_playbook.py` → `reports/playbook-<date>.html`。
- `--capital 0`（默认）= **不考虑本金**（只给价位与风险 / 收益距离）。⚠️ 此时 `orders.rows[].w_pct` **恒为 0**；并发上限判据在 playbook JSON 的 `budget` 块（`over_max_pos` / `keep_n` / `keep_codes` / `drop_codes`）。**汇报必须说明「按止损距离升序取前 `budget.keep_n` 只，其余标『超并发上限·放弃』」。**
- 出报告前跑 `scripts/check_freshness.py`；交付前 `present_files`；改模块后跑 `scripts/selftest.py`（**741 项**）+ `scripts/smoke.py --date <date>`（**32 项**，项数随数据浮动）+ `scripts/gen_scripts_index.py --check`（清单一致性，改代码后必跑；**新脚本必须被自检覆盖才会从 C 档升 B**）。
- 计划书带「交付件溯源」块：`input_fingerprint` / `delivered_at`（**首次**交付时间）/ `restatements`。**重写次数 > 0 且用户已按早先那版下过单 ⇒ 以早先那版为准。**
- ⚠️ **`resolve_trade_date()` 返回元组** `(date, 来源说明)` ⇒ 必须元组解包或 `[0]`（曾把元组拼进文件名 ⇒ **天天产生垃圾文件且互不覆盖**）。
- ⚠️ **跳过判据的坑**：用「`playbook_<基准日>.json` 的 `generated_at` 是否早于今天 00:00」判「基准日未推进」**会被旁路**（别的进程当天重跑过即失效）⇒ **更稳的判据是「基准日是否推进」本身**。
- ★ **调度时点与基准日口径冲突（2026-10-08 实测，根因已定位）**：`config/settings.py: latest_trade_date()` **docstring 写「最近一个『已完成』的交易日」，实现却是 `opens[-1]`（≤today 的最大交易日）** ⇒ 交易日当天 09:00（开盘前）返回「今天」⇒ 涨停专题表必然 0 行 ⇒ `limit_up` fail 停止、下游 5 步 skip、`ALERT_NEEDED=1`（**结构性假告警，只要 09:00 跑就每天复现**）。修法二选一：① 调度移到收盘后（≥17:00）；② `latest_trade_date()` 加「当日未收盘则回退上一交易日」。**09:00 跑应取上一交易日。**⚠️ 选 ② 的连带影响：伪产物 `ladder_<当天>.json`（0 行）已写指纹，次日跨日重写会被 `freeze` 判漂移而**拒绝覆盖** ⇒ 须先清掉它再改口径。
- ★ **「基准日 ≈ 昨日」是假设，不是事实**：`live_today.py` 链路（旧买区 vs 今日实时价）隐含「阶段变化慢、隔夜可用」；**长假后首日不成立**（实测 20261008：基准日 20260930，隔 8 个日历日）⇒ 消费者 `build_live_report.py` 必须**现算 `_gap_info()` 间隔**并显式标注，禁止把基准日说成「昨日」。同理 `calendar_risk()` 以**运行时刻**为基准 ⇒ 交易日盘中 `next_trade_date == 今天`，文案不得写成「下一交易日 = <今天>」。

## 4. 结论与脚本（详见 `FINDINGS.md`）

- **结论锚点**（收益 / 几何 / 仓位 / 前视偏差的全部数字与依据）→ `FINDINGS.md` **§A**。
- **完整脚本地图**（回测 / 寻优 / 校验 / 报告一一对应）→ `FINDINGS.md` **§B**。
- 关键路径速查：编排 `engine/theme_pick.py`；买卖点 `quant/screen/levels.py`；可执行层 `scripts/build_playbook.py`；内容冻结 `datahub/freeze.py`；闭环 `scripts/settle_playbook.py` / `snapshot_members.py` / `daily_guard.py`。
- **定时任务**：主流水线 `e4f5a7e4`（每交易日 09:00）；看门狗 `5ad33aa8`（每交易日 11:00，只读）。

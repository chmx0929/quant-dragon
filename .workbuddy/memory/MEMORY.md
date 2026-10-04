# quant-dragon 项目记忆（长期）

> 只放「跨会话必须记住、否则会重复踩坑」的**硬规则**。日常流水见 `YYYY-MM-DD.md`。
> **★★ 实证结论锚点（收益/几何/仓位/前视偏差的全部数字与依据）与完整脚本地图已迁至同目录
> `FINDINGS.md`** —— 改任何配置/几何/仓位前先看它。详细推导另见 README §2.8b / §2.8b-1。

## 1. 运行环境（硬性）

- 跑数据/回测脚本**必须写全 `E:/anaconda3/python.exe`**（托管 Python 的 pandas 被 Windows
  应用程序控制策略拦截，**重装无效**；bash 裸 `python` 命中托管版）。
- 长任务日志写**项目内**（`data/backtest/*.log`），不用 `/tmp`；>2 分钟用后台，**不要套 `| tail -n`**
  （憋输出到 EOF）；`nohup &` 会被轮次结束回收 ⇒ 改前台 + `timeout` 分块。

## 2. 设计纪律（README「## 7」为全文）

1. **fail-closed**：题材不在启动/发酵期 → 不给买入推荐。
2. **可下单闸门 = 风险预算，不是盈亏比**：止损距离 ≤ `MAX_RISK_PCT`(30%) 且止盈距离 ≥
   `MIN_REWARD_PCT`(10%)。旧 `rr_ratio>=2.0` **已废弃**（胜率随 rr 单调下降，旧门槛恰拦掉占样本
   73% 的最好档 ⇒ 线上长期 0 推荐）。`rr_ratio` 只作展示，**不得作排序键**。
3. **无未来函数**；「已知局限」章节必须如实写。
4. 任何回测结论都要过**可交易性约束**；理想口径只作上界。
5. 抽样只用 `quant.screen.sampling.stable_sample()`（全项目唯一实现）；禁止 `list(set)[:k]`
   （字符串哈希每进程随机化）。
6. **排序不得用未验证打分**（按分数 Top-N 实测**负增量**）⇒ 线上确定性抽样，`candidate_score`
   只作解释标签。**分数可展示，不可用来选。**
7. `sort`/`sorted` 的 key 可能并列时**必须带唯一确定 tiebreak**（`ts_code` ✅ / `id()`、`hash()` ❌）。
   验收：`PYTHONHASHSEED=1` 与 `=999` 各跑一次，除 `generated_at` 外逐位一致（**同进程重跑测不出来**）。
8. **止损不是默认风控**（固定百分比止损与「低吸」买点结构性冲突）；任何止损设计须**先回测证明正增量**。
   线上低吸 `entry_mid − 6×ATR`（`levels.STOP_ATR_MULT`），结构位仅参考，**未经样本外验证**。
   **`stop_atr_mult=None` 会回退默认 6×ATR ⇒ `None` ≠ 不设止损**（只有 `<=0` 才是）；网格标签
   `stop无` 曾与 `stop6` 逐位一致 ⇒ 该档**从未被测过**。修复后 `stop6` +146.74% vs `stop无` +101.57%，
   但全网格 12 档 **Δ 4 正 8 负且变号 ⇒ 非稳定正增量**。
9. 改过分类器/筛选器后，`data/stages/`、`reports/`、`data/live/` 必须**重跑**。
10. **落盘派生物必须带「口径指纹」，不为旧格式兼容**；指纹须含**全部会改变内容的开关**
    （几何/池/阈值/天数/**题材来源**）；命中要**比对指纹**，不得只看「文件存在+条数相等」。
    事故：`plan_orders.pkl` 改代码后仍命中 ⇒ 结论从「全亏」翻到「全正」。
11. **回测与线上共用常量必须同源引用**（`PP.MAX_HOLD` = `levels.MAX_HOLD_DAYS`；
    `compute_levels` 被线上 `plan()` 与所有回测脚本共用）。
12. **口径变更必须重跑全部比较对象**，结论连着口径一起报。不要把「某口径下最好」写成「最好」
    （实测池 1→3 只/题材时名次整体翻转）。
13. **`--date` 不许硬编码；出报告前必须过新鲜度门**。统一走 `config.settings.resolve_trade_date()`；
    `build_playbook` 内置 fail-closed 门（判据是**真实数据终点**），不过则退出码 3，`--allow-stale`
    是唯一逃生口。只读体检 `python -m scripts.check_freshness --date YYYYMMDD`。
    过期修法顺序**不可颠倒**：`limit_up.engine` → `theme_pick` → `build_playbook`。
14. **★ 消息驱动选股（用户初衷）**：要的是「**因政策/利好触发选股**」。链路 `theme_map.build_map`
    （政策门槛三通道 + 噪声过滤两道 + 题材名白名单）→ `theme_pick.resolve_themes`
    （ladder ∪ 消息，**消息题材优先**）→ `candidate.screen`（**仍是纯量价**）→ `levels`。
    - **定稿分层：消息只做题材发现，能否买一律走量价闸门（须当日涨停）**。`strong_relax`
      **默认 `False`**，放行须显式 `--strong-relax`（标注「未经验证的激进路径」）；
      依据：样本外 A/B 6 配置 Δ(B−A) **4 正 2 负、无单调性 ⇒ 无统计证据**。
    - 政策工具词**必须短语化**（裸 `利率`/`国债`/`交易费` 会误命中行情播报）。
    - 跨源重复**必须去重** `_dedup_key`（去非中文取前 16 字；一条转载曾使 count 虚高 9 倍）。
    - 题材名**必须过白名单 `THS_VERIFIED`**（写错**不报错**，静默作废该题材）；`THEME_ALIAS`
      归一化（「房地产开发」→「房地产」）。
    - **历史回补**：`pro.news()` 是滚动窗口不可回补；`pro.major_news(start,end,offset,limit)` 可回溯
      到 2024，★ **必须带时间后缀** `"YYYYMMDD HH:MM:SS"`（纯日期**静默返 0 行**）。
      产物 `scripts/backfill_news.py` → `data/news/backfill/`。
    - 回补 `category` **不得一律标 `policy`**（门槛第三通道会恒真 ⇒ 结论从 −9.15pp 翻到 +6.67pp）；
      `--reclassify` 可就地重标。
    - **预期/未然语气过滤**：`EXPECTATION_WORDS` ∧ 未命中 `POLICY_SETTLED` → 剔除；
      `_NOT_SETTLED` 必须并入 `has_expect`。
    - ⚠️ `DOMAIN_MAP` 触发词须排除「常规操作」（每日逆回购 ≠ 货币宽松，曾 221/241 天误触发）；
      `_FOREIGN_SUBJECTS` 须覆盖境外央行。
    - ⚠️ **`kpl_list` 题材标签结算最慢、且事后回填**：未就绪时梯队题材名整体不同（10-02 vs 10-01
      实测：化学制品/医疗服务/电池/出版/汽车零部件 → 机器人概念/AI视频/并购重组/物业服务），
      直接改变计划书清单 ⇒ **跨日对比前先确认两支梯队是否同一结算口径**，否则「变化」可能是回填假象。
15. **★ 交付件口径自洽必须机器校验**：单元自检再多也抓不到跨模块矛盾。`scripts/smoke.py` 用**冻结
    产物**做端到端断言 + 确定性锁（离线重算 `build_orders` 与冻结 JSON 逐位比对）。
    **首次运行即抓到交付件自我矛盾**。
16. **★ 执行假设必须显式检验，并分清「我算错了」与「我依赖什么」**：
    `scripts/backtest_exec_reality.py` 给 V0~V4 五变体。**表述纪律**：缺省口径若机制上成立，
    不能写成「偏乐观」，要写成「**收益来源被定位**」。
17. **★ 无人值守任务必须有心跳与失败告警**（最危险的是**静默失败**与**漏跑**；判据是「每步是否
    被显式登记为 ok」，**不是**「文件是否存在」）：`scripts/daily_guard.py`（`--begin` /
    `--step ok|fail|skip` / `--check`，退出码 1 = 需告警）。**软依赖失败记 `skip` 不记 `fail`**；
    上游失败后下游步骤也要**显式记 `skip`**，不许留空。
    - ★★ **`--check` 有致命盲区**（P0-2，2026-10-04）：它必须由主流水线**自己在最后一步**调用
      ⇒ 主流水线整体没跑（自动化停用 / 关机 / 半路中断）就**无人调用、无人告警**
      （监测者与被监测者是同一个进程）。修法 = `--watchdog`：不依赖任何「本轮」状态、
      只读心跳最后活动时间，判「**今天工作日但心跳今天没更新过**」，放进**另一个独立自动化**
      （`5ad33aa8`，每交易日 11:00）。⚠️ 判据用**日期**不用小时数（小时阈值**周一必然误报**：
      周五 09:00→周一 11:00 已隔 74h）；用 **weekday(Mon~Fri)** 不用交易日历（主流水线在
      非交易日**也会跑**并全记 `skip`，心跳照样更新）。⚠️ 判定写**独立文件**
      `data/live/watchdog.json`，**绝不写回 heartbeat**（否则自掩断档）。
    - **邮箱状态实测（2026-10-04）**：Agent Mail **连接器连通**，但**邮箱本体未开通**
      （`GetMe` → `{"_agentmail_meta":{"status":"not_bound"}}`）⇒ **邮件仍不可用**。
      主自动化 prompt 写成「未开通则只在回复里高亮，不要卡住」⇒ **回复即有效告警通道**。
18. **★ 回测 universe 无 PIT ⇒ 绝对收益一律降级为相对结论**：`ths_member` 无 in_date/out_date，
    用当前成分套历史（下界 2.45%），**对外数字必须带免责**。**改 plan/缓存内容必须同时改指纹**：
    `backtest_plan_portfolio.PLAN_SCHEMA` 必须 +1（已 1→2，因 plan 新增 `buy_low`），
    否则旧缓存静默命中、新逻辑变**空操作**。
19. **★ 不得以「口径更自洽」为由改动止盈/止损基准价或买卖点几何**：挂在买区**上沿**、止盈锚
    **中点**看似缺陷，实为**净正贡献**（中点低 `w/2` ⇒ 止盈更近、**止损更远**，而止损才是弱项）。
    「改对」成 `zone_ref="high"` 后收益 `+146.74% → +28.04%`、胜率 `68.0% → 49.5%`
    ⇒ **参数化默认值即定稿值，偏离须先回测证明正增量**。
20. **★ 「优化」必须交代代价，不能只报最好的一头**：`Spearman(跳空依赖度, 收益) = −0.779`
    ⇒ 「压低穿透占比 / 降低接飞刀依赖」的改进必须**同时报出收益代价**，否则等于把策略的
    收益来源当脏数据删掉。
21. **★ 环境/基准类判据缺数据必须 fail-closed，不得静默落到最宽松档**：**「判据取不到数」绝不能
    被解释成「判据不成立」**（旧 `bear = bool(env) and (...)` 在 `env=={}` 时返 False ⇒ 直落
    **attack（20 笔/100% 仓位，最激进档）**）。已加 `env_missing` 判据 + `ENV_STALE_MAX_DAYS=15`
    （容忍周末/长假/09:00 未收盘），进 `checks` 表可见；同理适用于基准、成本、涨停家数等一切
    「缺失即可放行」的判据。**验收法：`gate.checks` 条目数变化即判据集变了**（4→5 条即 P0-4 修复标志）。
22. **★ 报告正文结论数字必须从产物现算，不得硬编码**：`build_playbook` 第七节曾写死
    `+87.20%/+16.59%/…`（隐蔽在于一边展示新扫参表、一边引用旧口径）。现走 `_sweep_stats()`
    （含 `_bench_mdd()` 兜底读 `portfolio_*_<end>.json` 的 `benchmark.max_drawdown_pct`；
    ⚠️ sweep `window.start` 是**首个交易日**、CLI `--start` 是自然日，**不能拼精确文件名**）；
    取不到显示「—」（fail-visible），**绝不回退旧数字**。同类：**输入文件选择不得用 `st_mtime`**；
    **排序不得依赖上游行序**。
23. **★ 仓库根目录不放可执行脚本；不写「就地补丁脚本」**（`.patch_*.py`/`.refee.py` 用绝对路径
    改写正式源码且无幂等保护，重跑会重复注入；已 `git mv` 到 `.archive/20260930/oneoff/` 并加
    `.gitignore`）⇒ **同类需求直接改正式文件**。回测缓存统一走 `quant/backtest/cache.py` 的
    `dump_pickle`/`load_pickle`（**失败不静默**）；清理走 `scripts/prune_cache.py`（**默认 dry-run**；
    2026-10-03 实跑：**1.3GB → 698MB**，每族保留「覆盖期最长 + 最新」那份）。
    ★ **别顺手清掉** `*.pre-rerun.bak.json`（改动前取证，冻结模块 `SKIP_MARKERS` 专门跳过）
    与 `artifacts/`（本地取证，已 gitignore）。
24. **★ 「每题材挂几只」是策略参数，必须与回测定稿同源**（2026-10-03，Round 4 P0-1）：
    回测是 `build_plans(per_theme=1)`，线上此前**完全不按题材筛**（只做 `max_pos` 截断）
    ⇒ 实测 2.33 只/题材；池 1 最好 +146.74%/中位 +34.92%，池 5 中位 +28.03%（基准 +29.70%）
    ⇒ **池越大中位越向基准塌**。现默认每题材 1 只、池取「低吸」路径（＝回测 `la_check` 宇宙，
    强势股路径须 `--include-strong`）。**顺序必须「先过完入场过滤、再抽样」**（回测 `ok` 池
    即过滤后的集合）；反过来写会造出「抽到的那只刚好不可下单 ⇒ 该题材空仓」的伪约束。
    ★ 可用性质：`stable_sample(stable_sample(Q,3),1) == stable_sample(Q,1)`（sha1 升序取前缀）
    ⇒ **不必改 `low_absorb`/`theme_pick`** 就能与回测选中同一只票。
    ⚠️ 残余差异：回测 `build_plans` **不看**风险收益闸门 ⇒ 线上订单会**更少**（方向更保守）。
25. **★ 已交付的派生物不许被重跑静默改写（输入也要冻结）**（2026-10-03，Round 4 P0-2）：
    实测同一基准日 `20260930` 相隔 42 分钟两次运行，playbook **13 只 → 14 只**、题材集合都变了；
    根因在**输入侧**（`pro.news()` 滚动窗口不可回补 + `ths_member` 按「跑的那天」返回**当前**成分）。
    修法 `datahub/freeze.py`：sidecar `<artifact>.fingerprint`，**封存判据 `artifact_date < today`**
    （★ 刻意**不用**「早于最近交易日」—— 长假会误判节后首日的正常运行）；跨日重写默认**拒绝并保留
    旧文件** + 记 `data/freeze/conflicts.jsonl`；`--force-refreeze` / `QUANT_FREEZE=0` 是仅有的逃生口；
    内容比对**剔除 `generated_at`**。接线 5 处：ladder / theme_pick / playbook / news（追加型：已封存
    日期不许追加）/ member_snapshot。CLI `python -m datahub.freeze --check|--conflicts|--seal-scan`。
    ⚠️ **两个已踩的坑**：① **sidecar 后缀绝不能以 `.json`/`.jsonl` 结尾** —— `theme_pick_*.json`
    这类通配会把它吞掉（`smoke.py` 真把指纹文件当产物、整轮断言对空对象跑；`settle_playbook` 也会
    取错），现用 `.fingerprint` **并**给三处通配加「8 位数字」过滤；② 「已封存 + 内容一致」分支
    **必须补封**，否则指纹永不建立、保护永不武装。
26. **★ 删已入库的报告/产物前，必须先查引用**（2026-10-03，Round 5）：
    至少两条 —— `grep -rl <文件名> --include=*.py`（脚本硬引用）+ 查 `README.md`。
    实测「长得很像旧报告」的文件可能是**活产线**：`live-action-20260930.html` 是
    `scripts/live_today.py` → `build_live_report.py` 链路的输出（README 提及该链路 7 次）、
    `intraday-and-backtest-20260930.html` 被 README 提及 2 次 ⇒ 两者初判「被取代」，实为在用。
    **判据是「产出它的脚本还在不在、README 还提不提」，不是「日期旧不旧」。**
    另：`reports/theme_pick_*.json` / `playbook_*.json` 是 P0-2 冻结体系的**输入/产物**，
    连同 `.fingerprint` sidecar **一律不得删**。
27. **★ 测试里的日期也必须动态取**（2026-10-04）：纪律 13 在**测试**里的翻版 ——
    测试同样只能有一个日期来源，就是系统时钟。实测 `selftest.py` 的
    「freeze·当日改写放行」曾写 `artifact_date="20261003"` 当「当日」，
    **隔天即成都过去日**，被 `artifact_date < today` 判成跨日改写 ⇒ **必然误报 FAIL**。
    凡与 `datetime.now()` 比较的测试，**两侧必须取自同一个时钟**。
28. **★ 「冻结」有两种，别混用**（2026-10-04，Round 5 P0-1）：`frozen_write_json` = 整文件
    哈希（适合「一次生成、不再变」的派生物）；`frozen_write_jsonl_locked` = **按主键分片**
    锁定（适合 `settlement.jsonl` 这类「每行一主键 + 行内状态随时间推进」的产物）。
    **对推进型产物用整文件哈希 = 把正常推进判成改写 ⇒ 永远停在第一次跑的那天。**
    判据只比对 `facts = {主键值: 该行已锁定事实 sha1}`；新增主键放行、事实不变放行、
    事实变了或主键消失则拒绝。`LOCKED_FIELDS` **刻意不含 `status`**（推进不是改写）。
    ★★ **「空集哈希」是自锁死陷阱**：全 `pending` 日若落了哈希，等首笔平仓 facts 必变 ⇒
    被自己判冲突 ⇒ 结算永远无法前进。正解：无 `closed` 行时 `locked_facts()` 返回 `None`、
    调用方**不落键**。★ 另加 fail-closed：`facts` 键不在 `rows` 主键里（写错键名）会
    **静默失效** ⇒ 直接抛 `ValueError`。文件 `datahub/freeze.py::frozen_write_jsonl_locked`。
29. **★ 「文件存在 + 能解析 + 字段齐全」**≠**「内容有效」—— 必须有内容级闸门**
    （2026-10-04，Round 5 P1-1）：`scripts/check_data.py --upstream-only`（退出码 1 = 有问题）。
    分工：本闸门只管**内容**；「文件在不在」归 `daily_guard`（漏跑）与 `check_freshness`（新鲜度）；
    跨模块一致性归 `smoke.py`。四类判据：ladder（`total_limit_up>0` 且 **三个独立来源**的
    计数都等于它）/ news（行数>0、`dedup_key` 去重比 ≥0.5）/ member（`n_themes>0` 且自述==明细、
    无空概念）/ stages（`stage ∈ STAGE_META`**同源引用**、`buy_allowed` 一致）。
    已接入每日自动化 `e4f5a7e4` 第二步第 3 项。
    - ★ 踩坑①：**news 文件名是 ISO**（`news_2026-09-30.jsonl`），其余是 8 位
      （`ladder_20260930.json`）。只认 8 位 ⇒ news 被**全部跳过却仍显示 ✓**（静默漏检）。
    - ★ 踩坑②：必须排除 `.fingerprint` / `.pre-rerun.bak` 旁挂，否则把备份当正式产物。
    - ★ `data/stages/stage_<date>.json` **不是每日产出**（每日链路只在内存算 stage），
      指定日期无文件属正常 ⇒ 标 `[—] 不判`，不得当故障（否则天天假警报）。
30. **★ 冻结覆盖 10 类，且「体检名单」必须与「产出方接线」一起改**
    （2026-10-04，Round 5 P1-2）：`DEFAULT_TARGETS` = ladder / theme_pick / playbook /
    news / member_snapshots / **stages / levels / low_absorb / concepts(zhongjun) / live**。
    只加体检名单而产出方仍 `write_text` ⇒ 新产物没指纹 ⇒ 漂移检测恒为 0（等于没保护）。
    五个产出方已接线：`quant/limit_up/stage.py`、`quant/limit_up/zhongjun_scan.py`、
    `quant/screen/levels.py`、`scripts/low_absorb.py`、`scripts/live_today.py`。
    `daily_guard --check` 判据 D 并入**内容漂移**（只报 `drifted`，不报 `unsealed`
    —— 后者每天都有，会是噪声/狼来了）。
    - ★ 坑①：`date_of()` 原实现「取前缀后前 10 字符剔非数字」对
      `zhongjun_PCB_20260930.json` 只剥出 6 位 ⇒ **返回空 ⇒ 永不被封存**（静默漏保护）。
      已改为「找最后一个 8 位数字组」。
    - ★ 坑②：`SKIP_MARKERS` 曾在同文件重复定义**两次**，第二份静默覆盖第一份
      ⇒ 改第一份不生效。**同一常量只允许一份。**
    - ★ 坑③：`.json` 产物**不能**用 `frozen_write_text` —— `seal()`/`check()` 走
      `sha1_of_json_file`（剔除 `generated_at`），text 版是含它的整文件哈希
      ⇒ 口径不一致，`check` 会把每个 `.json` 产物误报成「已漂移」。一律用 json 版。
31. **★ 策略冻结期：零实盘样本下不许再调策略参数**（2026-10-04，Round 5 P2-1）：
    Round 1~5 的优化**全部依据回测**，线上至今 `n_closed = 0`。
    在零实盘样本下继续调参，正是本项目**自己已用数据证明过**的危险动作
    （反复重选是负贡献 / 网格扩容涌现假冠军 / 不存在最优几何）
    ⇒ 继续回测调参的期望收益**不是「可能有帮助」而是「已知有害」**。
    - 阈值 `SAMPLE_TARGET = 20`（人工风险偏好，**不是**拟合参数；
      依据主路径 100 笔/666 交易日 ≈ 每 6.6 交易日 1 笔 ⇒ 约 4~5 个月）。
    - ✅ 允许：修 bug / 加校验告警冻结 / 补文档自检 / 性能与可维护性 /
      **口径对齐（不改数值）** / 新增**信息类**指标（不参与选股排序）。
    - ❌ 不许：改选股规则、**几何**（`6.0/6.0/120` 是定稿值不是待调参数）、
      池只数（1）、仓位档位（10）、题材发现阈值。
      例外：实盘样本已指出方向错 ⇒ 可改，但必须写清依据是实盘。
    - 进度由 `daily_guard --check` 每日输出（读 `data/live/settlement.jsonl`，
      按 `details[].status=="closed"` **逐条**计数，不读各日自述的 `n_closed`；
      读不到 ⇒ 记 0，**fail-closed**）。详见 README §18。
      ★ 20 笔统计功效**很低**（16 个观测就能让名次翻转）⇒ 达标后也只能做方向性判断。

## 3. 交付约定

- 报告：深色自包含 HTML → `reports/<name>-<YYYYMMDD>.html`，**必须带「已知局限」章节**，末尾
  footer 声明「不构成投资建议」；结果 JSON 落 `data/backtest/`；报告脚本**复用**
  `build_portfolio_report.CSS/_svg`。
- **对用户交「动作清单」，不交「相对性研究结论」**：买什么/什么价/止损止盈在哪/买多少/总仓位
  上限/触发什么就不买 → `scripts/build_playbook.py` → `reports/playbook-<date>.html`。
- **`--capital 0`（默认）= 不考虑本金**（只给价位与风险/收益距离，不出股数金额）。⚠️ 此时
  `orders.rows[].w_pct` **恒为 0** ⇒ 曾误输出「清单合计 0% → 未触顶 → 按清单全下」。修法 =
  `compute_budget()` → playbook JSON 的 `budget` 块（`over_max_pos`/`keep_n`/`keep_codes`/`drop_codes`），
  报告文案与 smoke 共用同一判据；`orders.rows` 不动（结算与回测不受影响）。
  **汇报必须说明「按止损距离升序取前 `budget.keep_n` 只，其余标『超并发上限·放弃』」。**
- 出报告前跑 `scripts/check_freshness.py`；交付前 `present_files`；改任何模块后跑
  `scripts/selftest.py`（当前 **531 项**）+ `scripts/smoke.py --date <date>`（**32 项**，端到端；
  ⚠️ 项数会随数据浮动：有一条断言只在清单超并发上限时触发）。
- ★ **计划书带「交付件溯源」块**（P0-2）：`input_fingerprint`（ladder/theme_pick/news/
  member_snapshot 四类内容哈希 + 口径开关）、`delivered_at`（**首次**交付时间）、`restatements`
  （被重写次数）。**若重写次数 > 0 且用户已按早先那版下过单，以早先那版为准。**
- ★★ **`resolve_trade_date()` 返回元组 `(date, 来源说明)`，不是字符串** ⇒ 必须
  `date, src = resolve_trade_date(x)` 或 `resolve_trade_date(x)[0]`。2026-10-01 一天踩两次
  （元组拼进文件名 ⇒ **天天产生垃圾文件且互不覆盖**；元组塞进 `args.date`）。
  ⚠️ **「语法+导入通过」抓不到这类错误，只在真跑时炸 ⇒ 新增脚本必须真跑一次**；
  selftest 已加锁（合法写法只有元组解包与 `[0]`，覆盖 11 个脚本）。
- ⚠️ **跳过判据的坑（2026-10-02）**：例行任务用「`playbook_<基准日>.json` 的 `generated_at` 是否
  早于今天 00:00」判断「基准日未推进」，**会被旁路** —— 只要有别的进程/会话当天重跑过 playbook，
  `generated_at` 就是今天，判据失效、任务照常全跑。**更稳的判据是「基准日是否推进」本身**
  （`latest_trade_date()` vs 上次基线日期），mtime 类判据只能作辅助。

## 4. 头号结论（★ 完整版与全部依据见 `FINDINGS.md`）

- ★★★ **组合层 ≈ 买入持有上证**；**「+146.74%」是 96 组合里选出的第 1 名，不是预期收益**。
  各挂单池**中位 ≈ 基准 +29.70%**（池1 +34.92% / 池3 +29.35% / 池5 +28.03%）。
  **报数字必须「中位数」与「最好值」并列；不承诺超额收益，价值在亏损上界。**
- ★★ 定稿 = `tp6/stop6·120日` + 池 **1 只/题材** + 仓位 **10**：+146.74% / 胜率 68.0% /
  回撤 16.63% / 100 笔；OOS **+17.26%**。✅ **线上已对齐（2026-10-03 P0-1）**：`build_playbook`
  默认 `per_theme=1` 且池取「低吸」路径 ⇒ 实测 20260930 **14 只 → 5 只**。
  残余差异：回测不看风险收益闸门，线上保留 `feasible` ⇒ 订单**更少**（方向更保守）。
- ★★ **不存在最优离场几何，也不存在普适最优仓位**（仓 8/10/12 是宽度 ≥3 的平台）；线上
  6.0/6.0/120 与仓位上限 10 是**定稿值不是最优值**。**不要在仓位维度继续择优**（网格扩容会
  「涌现」假冠军，样本外全线证伪）。
- ★★ **收益高度依赖「接飞刀」**：42% 成交发生在**开盘跳空跌破整个买区**的日子；剔除后
  +146.74% → **+56.31%**、回撤 16.63% → 33.09%。**表述纪律：这是「收益来源被定位」，
  NOT「原口径偏乐观」。**
- ★★ **过拟合检验**：PBO 0.184（选参过程稳健）但 **DSR ≈ 0 ⇒ 不显著**，**不宣称统计显著**；
  选型依据 = 结构稳健 + 一次人工风险偏好判断 ⇒ **用结构结论定配置，一次定死**。
- ⚠️ **绝对收益含成分股前视偏差**：`ths_member` 无 PIT，40 题材 / 4158 成员中 **102 只（2.45%）**
  `list_date` 晚于回测起点 = **可证明的下界** ⇒ **对外数字必须带免责**。
- ⚠️ **止损并非「从未触发」**（2026-10-03 修正，旧陈述已作废）：那是 `stop_atr_mult=None`
  回退默认 6×ATR 那个 bug **修复前**的残留。修复后池1仓10 实测 `stop6` **+146.74%**（100 笔，
  回撤 16.63%）vs `stop无` **+101.57%**（84 笔，回撤 26.02%）；池3 反向（+18.86% vs +108.24%）
  ⇒ 结论只能是「**方向随挂单池变号**」，与纪律 8 一致，**不是稳定正增量**；仍**未过样本外**。
- ★★ **消息「题材发现能力」结论：消息没有发现优势**（P2-2 实测，`news_discovery_metrics.py`）：
  窗口 20251009~20260930（241 日 / 政策题材 8 个）—— ① 消息率先发现率 **3/8=37.5%**；
  ② 天数差中位 **−35 日**（落后 5 / 领先 2）；③ 消息命中时**早段率 75.3%**（首次命中 7/8）。
  ⇒ **消息不是「发现器」，是「对已在池内题材的早段确认信号」**；①② 与 ③ 问的是**不同问题**
  （窗口内首次先后 vs 落地当下位置），不矛盾。**收益维度的 A/B 仍是 Δ4正2负、无证据。**
- ★ **发现类指标的铁律：结论强依赖「发现」的阈值，必须连着阈值一起报**。`min_up=1` 时
  银行/证券/半导体几乎每天都有 1 家涨停 ⇒ 量价「必然」更早 ⇒ ①② 退化成**同义反复**。
  默认对齐线上 `min_limit=3`，并出 1/2/3/5 敏感性表（率先率 12.5%→37.5%）。
- ⚠️ **阈值化数据不得用于「原始状态」判定**：③ 若用**按 min_up 过滤后**的涨停字典，
  1~2 家的题材会算成 0 家、整批落进「未启动」（`min_up=3` 时**启动期桶恒为 0**，
  极具欺骗性）。必须另取 `min_up=1` 的原始家数 —— 已加自检回归锁。
- ★ **P2-3 `scripts/` 活性清单**：`scripts/README.md` 由 `scripts/gen_scripts_index.py`
  **机械生成**（49 脚本：A 线上 10 / B 工具 39 / C 孤儿 0），`--check` 校验一致（不一致退 3），
  自检**当场锁**「改了脚本不重跑生成器即失败」。清单刻意**不含时间戳** ⇒ 是代码结构的纯函数。
- ★ **引用判定不能用「整文件文本搜索」**：注释/docstring 里随口一提就会被算成依赖
  （实测 `selftest.py` 因此被误判为「被 `datahub/` 引用」而上到 A 档）。必须走
  **AST 代码标记**（剔注释与 docstring，但**保留字符串常量** —— importlib 动态加载
  与 `ROOT/"scripts"/"x.py"` 两类真实依赖都藏在字符串里）。
- ⚠️ **自动化「提示词」在应用侧，仓库里只有「执行记录」**（`automations/*/memory.md`）
  ⇒ 记录里未必提到脚本名，**不能**用它自动推导「哪些脚本在线上跑」。
  正确做法：**人为明列 `DAILY_PIPELINE` 且每条附依据**（可审计），并锁「文件真实存在 + 带依据」。

## 5. 关键路径

- 编排 `engine/theme_pick.py`；买卖点 `quant/screen/levels.py`；可执行层 `scripts/build_playbook.py`；
  新鲜度 `scripts/check_freshness.py`；**内容冻结** `datahub/freeze.py`（整文件 `frozen_write_json`
  / 分片锁定 `frozen_write_jsonl_locked` / 覆盖 10 类产物 + `daily_guard` 判据 D 查漂移）；
  自检 `scripts/selftest.py`（640 项）+ `scripts/smoke.py`（32 项）；
  数据体检 `scripts/check_data.py`（OHLC + **上游内容闸门** `--upstream-only`）；
  **消息题材发现指标** `scripts/news_discovery_metrics.py`（信息类，不入排序）；
  **`scripts/` 活性清单** `scripts/README.md`（机械生成 `gen_scripts_index.py --check`）；
  闭环 `scripts/settle_playbook.py` / `scripts/snapshot_members.py` / `scripts/daily_guard.py`
  （`--check` 本轮健康 + `--watchdog` 独立看门狗）。
  **完整脚本地图（回测/寻优/校验/报告一一对应）见 `FINDINGS.md` §B。**
- **定时任务**：主流水线 `e4f5a7e4`（每交易日 09:00）；看门狗 `5ad33aa8`（每交易日 11:00，只读）。

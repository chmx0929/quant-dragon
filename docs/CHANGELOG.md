# 变更与复盘流水（从 README 拆出）

> 2026-11-03：README 达 4823 行、承担五种职责，通读约 2.6 小时。
> 本次把**纯流水章节**（按日期/轮次记录的历史）迁到这里，README 只留
> 说明书（§1–§9）、纪律（§7）、冻结期（§18）、实证结论（§22/§26）、日常操作（§27）。
> **章节编号一个没改** —— 代码与文档里 76 处 `README §x` 引用全部仍然有效，
> 需要正文时按编号在本文件里搜同名标题即可。

---

## 10. 历史沿革

- 第 1–3 轮：搭系统骨架、题材阶段判定、买卖点方案（详见 `.workbuddy/memory/`）。
- 第 4 轮：分时买点模块（tushare 分钟级）+ 全样本 A/B 复核 + 限流器。
- 第 5 轮：可交易性约束回测（四档口径）+ 严格卖出端 + 项目清理 + 盘中实盘建议脚本。
- 第 6 轮：**全项目审计**。修复 10 类缺陷（详见下节），把回测抽样改为可复现并重跑，
  合并重复的新闻归档；新增统一取数层 `datahub/daily_history.py` 与题材上下文
  `quant/limit_up/theme_ctx.py`（题材 API 调用下降约 50 倍）；
  新增回归自检 `scripts/selftest.py`（34 项，不联网）。
- 第 7 轮：**项目扫描 + 专家团会诊**。识别 10 项可优化点（P0×2 / P1×2 / P2×4 / P3×2），
  六个专业视角独立给出建议（量化方法论 / 工程架构 / 风控 / 实盘执行 / 数据工程 / 策略进化），
  汇总为 11 条优先级行动 → `reports/project-audit-20260930.html`。
  结论：无功能性缺陷（34 项自检全过），缺口集中在**工程基础设施**与**验证闭环**。
- 第 7 轮·执行：**清完 P0 两项**。① `.gitignore` + `git init`，89 文件入库、
  602MB 缓存零污染（首次提交 `2b06c6a`）+ `.gitattributes` 统一换行符；
  ② `daily_history.py` 加三层 OHLC 数据质量闸门（读盘/接口/落盘），
  新增 `scripts/check_data.py` 巡检工具。**关键发现：初版涨跌幅校验会误删次新股上市首日
  数据（实测 +418% 是真实行情），故加 5 日豁免。** 自检 34 → 48 项。
- 第 8 轮（P1-3）：**验证线上主推路径**。在 `backtest_ab_tx.py` 内逐条等价实现
  `low_absorb.py` 的 7 条规则，新增 `B2`（同抽样，隔离规则条数）与 `B2T`（线上打分排序）
  两组、四档口径并行。把可交易性回测从「三组 × 四档」扩为「五组 × 四档」，
  A/B/C 三组结果与基线**逐位一致**（零副作用）。新增规则漏斗统计与
  `scripts/build_p1_report.py` 交付报告。自检 48 → 67 项（含 7 项线上/回测阈值「源码锁」）。
  **结论：主推路径有效（t=−18.88），但 4 条增量约束与打分函数无增量收益（t=+1.13/+1.43）；
  扣 0.3% 滑点后期望 ≈ 0。**
- 第 9 轮（P1-4，本轮）：**补组合层风控**。新建 `scripts/backtest_portfolio.py`
  —— 项目**第一个有资金约束的回测**：100 万本金、最大并发持仓、板块敞口上限、
  T+1 开盘买、整手取整、双边成本（0.175%/0.225%）、一字板约束、可选止损与环境开关，
  72 配置网格 + 资金曲线 + 最大回撤 + 分年拆解。交付 `scripts/build_portfolio_report.py`
  → `reports/portfolio-20260930.html`。自检 67 → **98 项**（新增 31 项组合层断言，
  含 4 项主循环源码锁）。同时完成 4 份专家团交接的**事实闸门合并**
  （`scripts/build_pd_evidence.py`，4 成员 / 66 证据 / 10 结论 / 3 冲突，`final_allowed=true`）
  与依赖锁定 `requirements.txt`。
  **三条结论：**
  ① **不应投入真金** —— 72 配置里仅 3 个（4.2%）跑赢买入持有上证（+29.31%），中位亏 39.3%；
  ② **波动拖累是结构性的** —— B0 逐笔算术 +0.183% 却被 0.475pp 的 σ²/2 拖累打回 **−0.292%**，
  「正期望」在复利里变成「负期望」；
  ③ **打分选股是负增量** —— 3 源 × 3 个 Top-N 全部为负且随集中度单调恶化，
  「按分数排序取 Top」须废弃。
  **并且推翻了自己上一轮的建议**：把 4 条约束降为打分项（B3）实测 −2.63% 差于
  保留硬门槛（B2）+1.76%，**硬门槛保持原样**。
- 第 9 轮·落实：**废弃线上「按分数排序取 Top」**。新建
  `quant/screen/sampling.py::stable_sample`（三份抽样实现合并为一份），
  `low_absorb.py` 取票改为抽样（与已验证的 B2 组同口径）、`score` 降为解释标签，
  `theme_pick.py` 移除 `candidate_score` 排序键并去掉二次切片。
  自检 98 → **110 项**（新增 `_sampling_checks()`，含「共享实现 == 改动前内联实现」
  的逐位比对锁）。**重跑 40 板块回测做零漂移复核：除时间戳外逐位一致。**
- 第 9 轮·样本外与止损（本轮收尾）：**清掉 P1 剩余三项（8/9/10）**。
  - **P1-9 滚动窗口样本外检验**：新建 `scripts/backtest_walkforward.py`
    （IS 250 / OOS 63 / 步长 63，6 窗 + 单次留出 + 安慰剂 2000 次 + 维度稳定性）
    与 `scripts/build_walkforward_report.py` → `reports/walkforward-20260930.html`（8 节）。
    **★ 决定性发现：反复重选是负贡献** —— 每窗重选 `+21.8%` **<** 选一次 `+45.81%`（差 24pp）；
    **维度稳定性**：候选源 / 题材敞口 / 止损 / 环境开关 **4 个维度 6 窗 100% 一致**（结构结论），
    只有「最大持仓」抖动 3 种（噪声维度）。安慰剂 p = 0.0575（边缘）/ 分位 p = 0.2059（不显著）。
  - **P1-8 止损**：`grep` 确认**线上根本没有 8% 止损**（全部来自
    `quant/screen/levels.py` 的 ATR / 结构位 ⇒ ≈ `close − 2.4×ATR`）**⇒ 待办前提被推翻**。
    补做控制变量实验（13 配置，固定 B0/敞1/up+range，只动止损）：
    固定 8% 在 5/10/20 仓下**全为负且回撤全部最大**（5 仓 −46.34% / 回撤 56.27%）⇒
    **「固定百分比止损有害」可采信**；ATR 止损**符号不定**（5 仓/10 仓负、20 仓正）⇒
    **证据不足，本轮不改线上**；倍数维度**非单调**（×1.5 +15.12 → ×2.4 −22.99 → ×4.0 +83.98）⇒
    **不可择优**（×4.0 只是宽到几乎不触发 ≈ 无止损）。
  - **P1-10 无序说明**：`theme_pick.brief()` + `low_absorb` CLI + 两份报告各加显式声明
  - **审计自查**：候选清单按 `ts_code` 升序（现已改为按止损距离升序），
    **「第一条」不代表「最好」**，优先级看 `feasible` 与 `risk_pct`。
  - **★ 自查抓到真缺陷**：`diagnose_selection` 的 `scored.sort(key=lambda t: -t[0])`
    **无 tiebreak**，而候选来自 `build_signals` 遍历 **set** ⇒ 迭代顺序随 `PYTHONHASHSEED` 变化，
    打分粗粒度、并列极多 ⇒ Top-N 抽到不同的人，`selection_diag` 数字逐次漂移 0.01~0.03pp。
    修复为 `key=lambda t: (-t[0], t[1])`，并新增 `--diag-only` 做跨进程校验
    （种子 1 与 999 除 `generated_at` 外**逐位一致**）。
  - 自检 110 → **139 项**（新增 26 项止损/ATR 断言，含「ATR% 与 `quant/screen/levels.py::atr`
    **逐字同值**」锁与 `_atr_pct_at` 缺失返回 `None` 的边界锁；源码锁 4 → 11 项）。
  - **零漂移复核**：主网格 72 配置（剔除新增 `stop_mode`/`stop_atr_mult` 字段后）
    与备份**逐位一致**；滚动窗口结果与修复前**也逐位一致**（证明 tiebreak 修复
    只影响 `selection_diag`，不动资金曲线）。
  - 审计 skill 新增**陷阱 137**（逐笔算术均值 ≠ 组合几何均值），157 条。

- **第 10 轮（本轮）：从「研究结论」到「动作清单」，并推翻自己 2 个结论。**
  用户明确反馈「不要再给『低吸比追涨好』这种研究探索性结论，要能照着下单的方案」。
  1. **新增可执行层** `scripts/build_playbook.py` → `reports/playbook-<date>.html`（8 节）。
     环境闸门（政策写死，非拟合）→ 总仓位上限；固定分数风险法 → 逐只股数；
     并把「今天/下一个交易日该做什么」写成动作卡。
  2. **★ 自查抓到第二个真缺陷（缓存污染）**：`plan_orders.pkl` 是在「结构止损」年代写的，
     止损被算到买区**上方**（stop 8.39 / entry_mid 7.69），而代码已改成 `entry_mid − 6×ATR`（4.21）。
     旧缓存只校验天数 ⇒ 通过校验 ⇒ **用过期止损价跑完全部 10 个配置**，
     结论是「全部亏损 −22%~−55%」。修复后（并让兜底持有与线上同源 = 120 日）：
     **全部正收益（−6.6% ~ +47.5%）**。`build_plans` 现按几何 + 挂单池大小分文件缓存并写指纹，
     **不为无指纹旧格式做兼容**。
  3. **★ 三次复核推翻「宽波段 > 窄波段」**：把挂单池从 1 只/题材换成 **3 只/题材（= 线上口径）**，
     `tp6/stop6·120日` 从 **+87.20%（全场第一）** 掉到 **+16.59%（中下游）**；名次整体翻转。
     16 个观测中位 **+27.5%**，跑赢上证（+29.31%）仅 **8/16**；最大回撤中位 **27.6%**（指数 14.7%）。
     ⇒ **撤回「宽波段更好」；不存在最优几何；这套系统在组合层约等于买入持有指数。**
  4. 顺手修掉 `theme_pick` 的 `rr_ratio` 排序键与 `brief()` 声明的自相矛盾；
     删除已无用的 `rr_min` 形参（`compute_levels`/`plan` 全链路）。
  5. **项目清理**：删除 12 处 `__pycache__`、31 个散落 `.log`、7 个 `.bak.json`、
     `.archive/verify/`（6 张校验截图）、`.archive/tmp-sm/`（4 个临时脚本）。
     保留 `data/backtest/cache/`（852MB，gitignored 且可重建，删除代价是重跑 20+ 分钟）。
  6. **修正一处数据缺口**：`data/limit_up/ladder_20260930.json` 原为 0 涨停（抓取失败），
     已用 `quant.limit_up.engine` 重建 → **48 家涨停 / 最高 7 板**（与专家团「40~110 家」区间吻合）。
  7. 自检 139 → **181 项**（新增 `_plan_parity_checks` 11 项 + `_playbook_checks` 26 项 +
     其余分布与健壮性断言）。
  8. 审计 skill 新增**陷阱 138**（无 tiebreak 排序 = 跨进程不可复现）→ 159 条。

## 11. 审计修复记录（2026-09-30）

| # | 缺陷 | 影响 | 位置 |
|---|---|---|---|
| 1 | 盘中操作卡读错键（`day_stop` vs `stop_loss`） | 12 张卡的「计划止损」恒为空 | `scripts/live_today.py` |
| 2 | 题材阶段读陈旧快照，与候选池不同源 | 报告自相矛盾：阶段表说不可买、候选池标推荐 | `scripts/live_today.py` |
| 3 | `rt_tick` 被缓存 180 秒 | 盘中重复取快照读到旧价 | `datahub/rate_limit.py` |
| 4 | 限流误判用裸子串 `"rate"` | `generate` 之类普通异常被重试 4 次、白等 30 秒 | `datahub/rate_limit.py` |
| 5 | 龙头判定 `first_time` 排序写反 | 封板时间缺失者反而当选龙头；变长字符串字典序≠时间序 | `quant/limit_up/ladder.py` |
| 6 | 新闻落盘文件名随调用方口径漂移 | 同一天分裂成两个文件、去重失效（实测重复 1500 条） | `quant/news/pipeline.py` |
| 7 | `--dry-run` 仍写采集日志 | dry-run 并非真的不落盘 | `quant/news/pipeline.py` |
| 8 | 回测抽样用 `list(set)[:k]` | 样本每次运行都不同，**结论不可复现** | `scripts/backtest_ab_*.py` |
| 9 | 涨停分支买区未保序 | 低波动个股出现「上沿 < 下沿」 | `quant/screen/levels.py` |
| 10 | 适配器/均线回测绕开限流器 | 前台后台并发必撞频率超限 | `datahub/adapters/tushare_adapter.py`、`quant/gate/ma_timing.py` |

同时修掉：`candidate.py` 硬编码起始日期、`zhongjun_scan` 漏掉的 ST 过滤、
`build_evidence.py` 的导入即写盘副作用、板数分布的字符串排序、
`stage.py` 的死代码。

回归自检：`E:/anaconda3/python.exe scripts/selftest.py` → **265 项全部通过**。
（演进：34 → 48（数据质量闸门）→ 67（线上口径一致性）→ 98（组合层）→ 110（抽样合并）
→ 139（止损 / ATR 口径 / 跨进程可复现）→ 181（缓存指纹 / 环境闸门 / 固定分数仓位）
→ 195（数据新鲜度门 / 统一日期解析）→ 225（消息驱动选股 / 题材名白名单 / 噪声过滤）
→ **265**（消息噪声短语化 / 预期过滤 / 跨源去重 / 历史回补通道 / 跨期 A/B 回测 / 报告脚本锁 / fail-closed 默认 / 放行诊断））

## 12. 架构改造记录：消息驱动选股（2026-09-30 改造 → 2026-10-01 样本外验证）

| # | 缺陷 | 影响 | 位置 |
|---|---|---|---|
| 1 | ★★ 消息数据**只写不读** | 政策利好对推荐结果**零影响**，与项目初衷（政策触发选股）实质性偏离 | `quant/news/pipeline.py`（无消费者） |
| 2 | ★ `candidate.py` 声称第 1 条前提是「有政策/事件催化」 | 文档与实现不符（陷阱 124 实例） | `quant/screen/candidate.py` |
| 3 | ★ 映射题材名未经校验 | `"东数西算(算力)"`（正则解释括号）、`"基建"`（同花顺无此题材）**静默命中失败**，题材作废但报告照常生成 | `quant/news/theme_map.py` |
| 4 | ★ 同一板块两个名字 | ladder 给「房地产开发」(10 只)、消息给「房地产」(88 只) → 被当成两个题材各跑一遍 | `engine/theme_pick.py` |
| 5 | 消息噪声未过滤 | 1,266 条正面消息里大量个股回购公告与海外央行动作（靠"首次"+正文"交易费用"混入 `证券` 题材 20 条） | `quant/news/theme_map.py` |
| 6 | `daily_run` 题材来源写死 `ladder[:3]` | 即使 `theme_pick` 支持消息驱动，日跑链路仍走纯量价 | `engine/daily_run.py` |
| 7 | ★★ 政策工具含**裸词** `利率`/`国债`/`交易费` | 误命中纯市场描述（「美国30年期国债收益率」「毛利率弹性」），把行情播报当政策 | `quant/news/sentiment.py` |
| 8 | ★★ 「货币宽松」触发词含 `逆回购`/`MLF` | 每日逆回购是**常规操作** ⇒ 该题材一年触发 **221/241 天（92%）**，等同噪声 | `quant/news/theme_map.py::DOMAIN_MAP` |
| 9 | ★ 「预期/传闻」类消息被当政策事件 | 「央行**或将**降息」「**预计**出台」在政策工具命中下被放行 | `quant/news/sentiment.py`（新增 `EXPECTATION_WORDS`/`POLICY_SETTLED`） |
| 10 | ★ 同一消息被多家媒体转载，条数虚高 | 一条育儿补贴消息被 **9 家**转载 ⇒ count 虚高 9 倍，干扰阈值判定 | `quant/news/theme_map.py::_dedup_key` |
| 11 | ★★ 回补数据 `category` **一律标 `policy`** | 门槛第三通道**恒真** ⇒「降息50个基点！直线大跳水」行情播报混入题材池 ⇒ 回测结论从 −9.15pp 翻转 | `scripts/backfill_news.py::to_news_rows` |
| 12 | ★ B 路径用回测现成 40 板块 | 那是按成分股数量取的**热门概念**，与政策**行业**题材仅 1 个交集 ⇒ B 完全不生效 | `scripts/backtest_news_driven.py::_resolve_policy_members` |

**新增模块/能力**：

- `quant/news/theme_map.py` —— 「消息 → 题材」映射层（政策门槛四道 + 噪声过滤两道 + 跨源去重 + 题材名白名单）
- `quant/news/sentiment.py` —— 政策工具/强信号**短语化** + 预期过滤词表 + 境外主权机构扩充
- `engine/theme_pick.py::resolve_themes` —— 题材来源统一解析（ladder ∪ 消息，分层确认）
- `engine/theme_pick.py::THEME_ALIAS` —— 题材名归一化
- `scripts/backfill_news.py` —— ★ **历史消息回补**（`major_news` 分页 → `data/news/backfill/`）
- `scripts/backtest_news_driven.py` —— 消息驱动 vs 涨停梯队对比实证
  （`--date` 单日 / `--start --end` **跨期 A/B**，含 `limitations` 边界声明）
- `scripts/build_news_backtest_report.py` —— ★ 样本外回测报告（复用 `build_portfolio_report.CSS/_svg`）
- `engine/theme_pick.py --theme-source / --strong-relax` —— 来源开关；放行为**显式 opt-in**（默认 fail-closed）

**实测增量**（20260930，购房贴息政策日）：消息把「房地产」「银行」推入题材清单，
其中**「银行」是涨停梯队完全没给出的**（贴息直接经办方，当日尚未涨停）。

**★ 样本外验证结论（2026-10-01，一年 241 交易日 / 493,609 条回补消息）**：
消息驱动**能「看到」涨停梯队盲区的题材**（定性事实，可靠），
但 **Δ(B−A) 在 6 配置下 4 正 2 负、区间 −5.26 ~ +11.83pp、无单调性 ⇒ 噪声非信号**；
A 跑赢上证 0/6、B 跑赢 1/6 ⇒ **组合层正增量仍无统计证据**。
⇒ **行动**：保留消息驱动作为**题材发现**能力（fail-closed 不放宽 `min_limit`），
瓶颈在**选股与离场**而非题材来源。详见 §2.11 与「已知局限」。

## 13. 专家团审计修复记录（Round 2 · 2026-10-01）

| # | 缺陷 | 影响 | 位置 |
|---|---|---|---|
| 1 | ★★ 默认 `--capital 0` 下 `w_pct` 恒为 0，报告据此判「未触顶」 | 交付件自我矛盾：头部写「最多并发 10 笔」、清单 13 行、正文却说「按清单全下」；「可下单标的 0 只」「其中 13 只放不下」也是错的 | `scripts/build_playbook.py::render/_fmt_orders` |
| 2 | ★★ 回测 universe 用**当前成分**套历史，且**从未量化** | 2.45% 成员在回测起点后才上市（可证明下界）；绝对收益不可信 | `quant/limit_up/*`（`ths_member` 无 PIT） |
| 3 | ★★ 选参过程**从未做过过拟合检验** | 无法区分「选出来的」与「挑出来的」 | 新增 `scripts/overfit_test.py` |
| 4 | ★ 成交假设、容量约束**从未被检验** | +146.74% 对「是否接飞刀」的敏感度高达 **−90pp**，此前无人知道 | 新增 `scripts/backtest_exec_reality.py` |
| 5 | ★ 建议发出后**没有任何结算闭环** | 「准不准」永远无法回答 | 新增 `scripts/settle_playbook.py` → `data/live/settlement.jsonl` |
| 6 | ★ 定时任务**静默失败/漏跑无人知晓** | 抓取坏了仍照常出报告；漏跑一步只有人看报告才发现 | 新增 `scripts/daily_guard.py` |
| 7 | ★ 自检 315 项**全是单元级**，抓不到跨模块矛盾 | 缺陷 #1 就是首次端到端冒烟跑出来的 | 新增 `scripts/smoke.py`（含确定性锁） |
| 8 | 主路径报告**缺等权/中证500 基准** | 只有上证一项基准，无法判断是否只是风格 β | `scripts/optimize_main_path.py` |
| 9 | `live_today.py`/`stop_stress.py`/`dynamic_position.py` 硬编码日期 | 换一天跑就静默用旧日期 | 同上（统一走 `resolve_trade_date`/`latest_trade_date`） |
| 10 | plan 缓存**不含字段结构版本** | 改动 plan 字段后旧缓存静默命中 ⇒ 新逻辑变空操作（历史事故再现风险） | `backtest_plan_portfolio.PLAN_SCHEMA` |
| 11 | ★★ `resolve_trade_date()` 返回**元组**却当字符串用（两处） | ① `snapshot_members.py` 产物名变成 `ths_('20260930', '用户指定').json` —— 它**已进每日任务**，不发现会天天产生垃圾文件且互不覆盖，PIT 历史作废；② `live_today.py` 的 `args.date` 变元组 ⇒ 报「未找到 <元组> 的候选池」 | `scripts/snapshot_members.py`、`scripts/live_today.py` |
| 12 | `live_today.py::build(date="20260929")` 仍有硬编码默认值 | 纪律 13 仍有一处漏洞 | `scripts/live_today.py`（改为 `None` 走统一解析） |
| 13 | ★ 报告模板用 `**加粗**`（Markdown 语法），**HTML 不渲染** | 交付件里**原样显示星号**（`playbook-20260930.html` 实测 6 处，用户直接看到 `清单 13 只**同时**触发止损时…`） | `scripts/build_playbook.py::md_bold`（统一转换 + selftest 防回归锁） |

> **教训（新纪律 15 的由来）**：`selftest` 的「语法 + 导入通过」**完全抓不到**上面第 11 类错误 ——
> 它只在**真正执行**时炸。⇒ **新增脚本必须真跑一次**（哪怕隔离目录 / 假参数），
> 并把「元组解包」做成 selftest 锁（合法写法只有 `date, src = ...` 与 `...[0]` 两种，覆盖 11 个脚本）。

**新增脚本**：`scripts/member_audit.py`、`scripts/snapshot_members.py`、`scripts/overfit_test.py`、
`scripts/settle_playbook.py`、`scripts/daily_guard.py`、`scripts/smoke.py`、
`scripts/backtest_exec_reality.py`。

**新纪律**：§7 第 15~18 条（交付件口径自洽须机器校验 / 执行假设须显式检验且分清「算错」与「依赖什么」/
无人值守任务须有心跳 / 无 PIT 时绝对收益降级为相对结论）。

**回归自检**：`E:/anaconda3/python.exe scripts/selftest.py` → **384 项全部通过**
（315 → 384，新增 69 项：budget 口径对齐 6 项、执行现实性开关 8 项、前视/过拟合审计 9 项、
冒烟确定性锁 5 项、心跳漏跑判据 5 项、`resolve_trade_date` 元组解包锁 11 项、
budget 产物冒烟 3 项、Markdown 加粗防回归 4 项、README 纪律锁 5 项，其余为脚本存在性与复用锁）。
端到端冒烟：`E:/anaconda3/python.exe scripts/smoke.py --date 20260930` → **33 项全通过**。
交付报告：`reports/audit-round2-20261001.html`（摘要 / 前视 / 过拟合 / 执行现实性 / 已知局限）。

## 14. 第三轮工程审计修复记录（Round 3 · 2026-10-01）

这一轮**不涉及策略口径**，全部是「会静默出错、但一直没人发现」的工程缺陷。
触发方式：全项目扫描 + 逐条到源码核实（不靠记忆），共 8 项，全部已修 + 加自检锁。

| # | 缺陷 | 影响（为什么是"静默"的） | 位置 |
|---|---|---|---|
| P0‑1 | 候选排序 `cands.sort(key=lambda c: -c.score)` **无唯一 tiebreak** | `score` 已 `round(2)`，并列时顺序随上游 `m` 的行序（tushare 返回序 / DataFrame 合并序）漂移 ⇒ 同一输入两次运行可能给出**不同候选序列**。违反纪律 7 | `quant/screen/candidate.py` → `rank_candidates()` |
| P0‑2 | 日线缓存写盘 `except Exception: pass` | 磁盘满 / 权限 / 长路径时**完全无声**，表现为「下次跑又要重取」而无从排查 | `datahub/daily_history.py::_write_disk` → `_DISK_FAILS` + stderr |
| P0‑3 | **11 个 CLI** 硬编码 `--date/--end` 默认值（`20260929` 等） | 忘记传参 ⇒ 静默用固定历史日，报告照样生成、数字照样自洽。纪律 13 当时只覆盖了 3 个脚本 | `candidate` / `levels` / `intraday` / `stage` / `zhongjun_scan` / `ma_timing` / 5 个回测脚本 |
| P0‑4 | ★★ 环境闸门指数取数窗口**写死 `20260701~20261231`** | ① 跑历史日期时拿到"今天"的指数；② 窗口取空 ⇒ `env={}` ⇒ `bear=False` ⇒ **静默判成「进攻」档（20 笔/100% 仓位）** —— 本轮回测数据里最激进的一档。典型 fail-open | `scripts/build_playbook.py::_index_env/env_gate` + 新 `ENV_STALE_MAX_DAYS` |
| P1‑1 | 盘中报告用 `st_mtime` 选输入文件、用 `datetime.now()` 当报告日期 | mtime 在 `git checkout` / 解压 / 复制目录后整体改变 ⇒ 同一批产物可能选出**不同输入**；报告日期用系统时间 ⇒ 不可复现 | `scripts/build_intraday_report.py` → `_name_date_key` + `resolve_trade_date` |
| P1‑2 | 回测缓存：4 处写盘静默 + 读盘静默；`data/backtest/cache` **1.3GB** | 写失败无声；损坏的 395MB 缓存被静默当未命中 ⇒ 白重拉一遍；`marketx_{start}_{end}.pkl` 单份 395MB，窗口挪一天就多存一份 | 新增 `quant/backtest/cache.py` + `scripts/prune_cache.py` |
| P1‑3 | 报告结论数字**硬编码**在 HTML 模板里（`+87.20%` / `+16.59%` / `8/16` / `14.73%` …） | 报告一边展示新扫参表、一边引用旧口径数字，**读者无从察觉**（审计清单「结论数字被硬编码进推送/文档而不回扫」） | `scripts/build_playbook.py::_sweep_stats` + `_bench_mdd` |
| P2‑1 | 仓库根目录躺着 3 个**已入库**的一次性就地补丁脚本；`merge_news` / `build_evidence` 硬编码绝对路径 | 补丁脚本用绝对路径改写正式源码且无幂等保护，重跑会重复注入；绝对路径换机器即失效 | `.archive/20260930/oneoff/` + `.gitignore` 根目录脚本规则 |

**关键证据（都是本轮实测，不是推断）**
- P0‑4 的 fail-open 已写成断言：`env_gate({}, …)["tier"] == "defend"`；旧实现下这里是 `"attack"`。
- P1‑3 的现算结果与原硬编码**逐位一致**（`+87.20% / +16.59% / +27.51% / +29.31% / 8/16 / 13/16 / 14.73% / 48%~83% / 47~296 次 / 665 日`）
  ⇒ 说明原数字当时是对的，但**口径一变就会变成假数字**；改成现算后渲染结果不变（`render()` 8 个 `<h2>`、无未解析占位符）。
- P0‑3 的锁是**全仓扫描**：任何 `--date/--end` 带 `default="20xxxxxx"` 都报错（`--start` 是刻意的回测窗口起点，豁免）。
- P1‑2 的排序键是 `(end↓, start↑)`：若按日期元组升序取末位，会**保留 1 个月的窄窗口、删掉 1 年 9 个月的宽窗口** —— 恰好丢掉最有价值的那份。

**新增工具**：`scripts/prune_cache.py`（缓存体检 + 清理，**默认 dry-run**）、
`quant/backtest/cache.py`（`dump_pickle` / `load_pickle` / `cache_report` / `prune_cache`）——
后者是 README「待办：抽取 `quant/backtest/common.py`」的第一步。

**新纪律**：§7 第 21~22 条（环境/基准类判据缺数据必须 fail-closed，不得静默落到最宽松档；
报告正文的结论数字必须从产物现算，不得硬编码）。

**回归自检**：`E:/anaconda3/python.exe scripts/selftest.py` → **521 项全部通过**
（415 → 521，新增 106 项：候选排序 tiebreak 6 项、日线缓存写盘 2 项、CLI 日期默认值全仓扫描 1 项 +
14 个脚本的源码锁 28 项、环境闸门 fail-closed 5 项、盘中报告确定性 3 项、缓存层 2 项、
结论数字现算 5 项，其余为 README/文档锁；2026-10-03 Round 4 再新增 38 项：
P0-1 挂单池抽样 10 项、freeze 冻结语义与接线 19 项、sidecar 命名/通配守卫 4 项、
溯源块 5 项）。端到端冒烟 `scripts/smoke.py --date 20260930` → **32 项全通过**
（清单 5 只已不超并发上限 ⇒ 「超发须明示截断」那条条件断言不再触发，故 33 → 32）。

---

## 15. 专家团优化落地（Round 4 · 2026-10-03）

来源：`reports/expert-advice-round4-20261003.html` 的三项取证发现 + 建议清单。
本轮执行其中的 **P0-1（挂单池对齐）** 与 **P0-2（输入冻结）**。

> ⚠️ 编号说明：本项目在 Round 3 里也用了 `P0-1/P0-2` 指代**另外两件事**
> （候选排序 tiebreak / 日线缓存写盘）。本节的 P0-1 / P0-2 指 **Round 4 建议清单**里的编号。

### P0-1 挂单池对齐：线上「每题材只数」≠ 回测定稿口径

| 项 | 回测（定稿） | 线上（改前） |
|---|---|---|
| 每题材候选数 | `build_plans(..., per_theme=1)` | **无限制**，只做全局 `max_pos` 截断 |
| 候选宇宙 | `la_check` = 低吸 7 条门槛 ∧ 非涨停 | 低吸（3 只）+ 强势股（3 只）并集 |
| 实测 20260930 | — | **14 只 / 6 题材 = 2.33 只/题材** |

**为什么必须在计划书这一层抽样就够**（不必改 `low_absorb` / `theme_pick`）：
`stable_sample(Q, k)` 的语义是「按 sha1 升序取前 k 个」，因此
`stable_sample(stable_sample(Q,3),1) == stable_sample(Q,1)` —— 取的是同一只。
而 `picks` 里「低吸」路径正是 `low_absorb` 内部 `stable_sample(qualified, 3)` 的结果，
池子与回测的 `ok` 同源 ⇒ 本层抽 1 只 ≡ 回测抽 1 只。

**顺序修正（本轮自查抓到）**：必须「**先过完入场过滤、再抽样**」。
回测的 `ok` 池是「已过完入场过滤」的集合，抽样在其后；线上对应的入场过滤是
`低吸路径 ∧ feasible`。若写成「先抽 1 只再判 `feasible`」，会造出
「抽到的那只刚好不可下单 ⇒ 该题材空仓」的伪约束 —— 实测 20260930 会从 **5 只缩到 3 只**
（挂单池实际只有 0.5 只/题材），而回测里这类候选本来就进不了 `ok` 池。

**改后实测（20260930）**：14 只 → **5 只**（6 个有候选的题材各 1 只，AI视频 唯一低吸候选不可下单 ⇒ 0 只）。
`engine/theme_pick.py --top 3` 与回测口径的差异不再影响结论。

**新增开关**：`--per-theme N`（默认 1；0 = 旧行为）、`--include-strong`
（把强势股路径也纳入挂单池；★ 该路径不在回测候选宇宙内，未经验证）。
报告第三节新增「挂单池口径」说明块，题材表新增「候选 → 可下单 → 入选」三级计数列。

### P0-2 输入冻结：同一交易日重跑会得到不同结果

**硬证据（本轮新发现）**：基准日同为 `20260930`，相隔 42 分钟跑两次每日流水线：

```
已提交 886cb56（generated_at 2026-10-02T08:29:28）  → 13 只
  题材 {东数西算, 医疗服务, 家用电器, 房地产, 水利, 电池}
被流水线覆盖（09:11:48）                          → 14 只
  题材 {AI视频, 东数西算, 家用电器, 房地产, 机器人概念, 水利}
```

同批被改写的文件：`data/limit_up/ladder_20260930.json`、`reports/theme_pick_20260930.json`、
`data/news/news_2026-09-30.jsonl`、`data/member_snapshots/ths_20260930.json`。

**根因全在输入侧，不在计算侧**：
1. 消息走滚动窗口采集（`pro.news()` 不可回补）⇒ 越晚跑拿到越多；
2. 成分快照按「跑的那天」拉 `ths_member` ⇒ 返回的是**当前**成分。

**后果**：已经交付、可能已被照着下单的计划书，会被后来的重跑**悄悄改写**，
而报告自身（时间戳 / 字段 / 格式）看不出任何异常。

**修法**：新增 `datahub/freeze.py`。

| 设计点 | 取值 | 理由 |
|---|---|---|
| 指纹载体 | sidecar `<artifact>.fingerprint` | 产物结构零改动 ⇒ 既有读取方零改动 |
| 封存判据 | `artifact_date < today` | ★ **刻意不用**「早于最近交易日」：长假期间「最近已完成交易日」会一直停在节前那天，会误判节后首日的正常运行 |
| 冲突动作 | **拒绝覆盖**、保留旧文件、打印告警、记流水 | 本项目的失效模式是**静默改写**，不是丢数据 |
| 逃生口 | `--force-refreeze` / `QUANT_FREEZE=0` | 显式、可审计 |
| 内容比对 | 剔除 `generated_at` | 不剔除 ⇒ 任何重跑都「像变了」，机制退化成「凡重跑必拒绝」 |

接线点 5 处：`quant/limit_up/engine.py`（ladder）、`engine/theme_pick.py`、
`scripts/build_playbook.py`（计划书本身）、`quant/news/pipeline.py`（追加型：已封存日期**不许追加**）、
`scripts/snapshot_members.py`（成分快照 —— 前视偏差的源头之一）。

计划书新增溯源字段：`input_fingerprint`（四类上游内容哈希 + 口径开关）、
`input_sources`、`input_knobs`、`delivered_at`（**首次**交付时间，非本次生成时间）、
`restatements`（被重写次数）；报告头部新增「交付件溯源」块。

**★ 本轮踩到的两个真 bug（都是自查抓出来的，已写成自检锁）**
1. **sidecar 命名被通配吞掉**：初版用 `xxx.json.fingerprint.json`，
   被 `theme_pick_*.json` / `playbook_*.json` / `ladder_*.json` 命中 ——
   `scripts/smoke.py` 真的把指纹文件当成了产物（「日期」解析成 `20260930.json.fingerprint`，
   整轮断言对空对象跑）；`settle_playbook` 排序后也会取到指纹文件当计划书。
   ⇒ 后缀改为不带扩展名的 `.fingerprint`，**并**给三处通配加「8 位数字」过滤
   （不依赖「命名恰好不撞」这一条守卫）。
2. **「已封存 + 内容一致」时漏建指纹**：这条分支原本直接 early-return，
   于是保护**永远武装不上** —— 每次重跑都走这条路，指纹永远不建立。
   ⇒ 该分支必须补封。

**同批次一致性维护**：计划书改版后 `data/live/settlement.jsonl` 里 20260930 的记录仍是旧计划的
14 条 `pending`。已重跑 `scripts/settle_playbook.py --date 20260930` 同步为 5 条
（全部仍是 `pending`：执行日是 20261008，10-01~10-07 休市，**未有任何成交**，
故不构成事实冲突）。改前的记录留在 `artifacts/settlement.before-p01.jsonl`。

**新纪律**：§7 第 23~24 条（每题材只数须与回测定稿同源且只许 `stable_sample`；
已交付派生物不许被静默改写，输入也要冻结）。

**新工具**：`python -m datahub.freeze --check` / `--conflicts` / `--seal <path>` /
`--seal-scan`（为存量产物就地补封，内容不改）。

**本轮未做（如实交代）**：仍未推送到 GitHub（用户明确「暂不考虑」）；代码提交哈希未纳入指纹
（`input_fingerprint` 覆盖输入侧，两者独立）。
★ 当时遗留的「1.26GB 缓存未真删」已于同日后续处理完毕，见 §16.2。

---

## 16. 运维记录：待办收拢与冗余清理（2026-10-03 晚）

### 16.1 待办收拢（TaskList 59 项全部 completed）

逐条核对而非直接关单，结论：8 项里只有 `#20` 需要真做，其余 7 项此前已落地。

| 任务 | 结论 | 核对证据 |
|---|---|---|
| #9 扫描整理 + 文档注释 | 已完成 | 被 #20/#21 覆盖 |
| #12 专家团会诊报告 | 已完成 | `build_audit_report` / `round2` / `round3` / `expert_advice_r4` / `pd_consult` |
| #20 清理无用文件 | **本轮执行** | 见 16.2 |
| #21 文档与注释 | 已完成 | `theme_pick` docstring、`rr_ratio` 排序键移除、`MAX_HOLD_DAYS=120`、requirements 锁版本 |
| #22 提交并展示 | 已完成 | 提交 `fcb928d` + 报告展示 |
| #30 跨期回测 | 已完成 | `backtest_news_driven.py::run_window` + `--three-way` + `limitations` |
| #31 文档/记忆/自检 | 已完成 | README §12 + 纪律 14 + 自检锁 |
| #55 抽样收敛 + 数字现算 | 已完成 | `ma_timing.py:198`、`stage.py:109`、`_sweep_stats()` + 自检 7 项锁 |

### 16.2 冗余产物清理

前置检查：`check_data`（1517 文件 / 脏行 0）、`selftest` 521/521。

**回测缓存**（`prune_cache.py --yes`，每族保留「覆盖期最长 + 最新」那份）：
删 9 个文件、**释放 595.9 MB、1.3GB → 698 MB**；另清 6 个 `__pycache__`。

**`artifacts/`（已 gitignore）**：删 22 个一次性产物、释放 2.07 MB ——
5 张渲染校验截图（`.gitignore` 注释已声明「每次改报告都会重新生成，无归档价值」）、
一次性探针脚本与配套日志（`probe_*.py` / `rerun.sh`）、同一动作的重复日志（每类保留最新 1 份）。
保留 11 个：P0-1 取证 3 份（`playbook-20260930.before-p01.*`、`settlement.before-p01.jsonl`）
与每类最新日志。

**`reports/`（已入库）**：删 6 份 —— 3 份被后续版本取代的报告
（`experts-consultation-20260929` 被 Round 2/3 审计 + `pd-consultation` 取代、
`theme-pick-plan-20260929` 被 `playbook` 体系取代、`system-overview-20260930` 被 README §4 取代）
+ 3 个中间产物 JSON（`candidates_20260929` 已被 `theme_pick_20260929` 完整包含、
`limitup_20260930_derived`、`daily_20260929` 被 `daily_20260930` 取代）。

> ★ **删除前必查引用**：`grep -rl <文件名> --include=*.py` + 查 README。
> 本次靠这一步挡下两起误删 —— `live-action-20260930.html`（`live_today.py` 的配套产出，
> README 提及该链路 7 次）与 `intraday-and-backtest-20260930.html`（README 提及 2 次）
> 初判像「旧报告」，实为**活产线**，均已保留。

**刻意不动**：`data/news/backfill`（438MB）、`data/daily`（45MB）—— 可重建但重建代价高
（需联网 / 耗 Tushare 配额），且都在 `.gitignore` 内、不影响仓库体积；
`*.pre-rerun.bak.json`（3 份改动前取证，冻结模块 `SKIP_MARKERS` 专门跳过）。

回归：`selftest` 521/521、`smoke` 32/32、`check_freshness` 新鲜。

#### 16.2b 2026-10-21 清理（第二轮，随全景流水线落地）

起点 **2.4 GB** → **2.0 GB**（释放约 **411 MB**），全程用项目自带工具 + 引用核查。

| 对象 | 动作 | 释放 |
|---|---|---|
| `data/backtest/cache/` | `prune_cache.py --yes`：`marketx` 3→1 份、`limits` 3→1 份 | **397.1 MB** |
| `artifacts/*.log` | `prune_cache.py --artifacts --yes`（保护 `before-`/`.bak`/`.pre-`）| 0.4 MB |
| `artifacts/*.png`（33 张）| 渲染校验截图，`grep` 全库零引用 | 11.1 MB |
| `artifacts/*.out`/`*.err`（52 个）| 一次性命令输出 | 0.24 MB |
| `logs/*.log|out|err`（41 个）| 运行时日志（`.gitignore` 已声明「每次运行新增、无长期价值」）| 1.14 MB |
| `**/__pycache__/*.pyc`（64 个）| 字节码，自动重建 | 1.26 MB |

**刻意不动**（删除前逐项核对禁删清单）：
- `data/news/news_*.jsonl`（462 MB）—— 舆情原始数据，不可回补（`pro.news()` 不回补，须用 `major_news`）
- `data/backtest/cache/` 下的 `plan_g_*`（20 个定稿几何）、`pit_931865CSI_*`（PIT 成分）、
  `portfolio_themes_40.pkl`(+`.vintage`) —— 这四类是**结论本身**，不是缓存
- `artifacts/*.py`（60 个取证脚本）与 `artifacts/selector_dataset_*.pkl`（79 MB 因子训练集）
- `reports/theme_pick_*.json` + `.fingerprint`（97 个冻结 sidecar 全部保留）
- `logs/automation/`（历史自动化日志，未确认无读取方前不删）

回归：`selftest` **1016/1016**、`gen_scripts_index --check` 一致（A15/B59/C1）。


### 16.3 专家团建议：尚未落地的部分

Round 4 的 P0 三项（挂单池对齐 / 输入冻结 / 失效结论修正）、P2-1（口径指纹）、
P2-2（待办回扫）、P2-3②（`heartbeat.jsonl` 入库 —— 核实**已入库**）均已完成。剩余：

1. **P1-1 策略失效监控（未做）** —— 分年收益 +67.76%(2024) → +37.48%(2025) → +7.54%(2026)，
   同源网格第一名 2026 年回吐 −19.63%，而日报只报「今天买什么」，不报「策略还灵不灵」。
   修法：新增 `scripts/strategy_health.py`（滚动 12 月窗 + 分年 + 相对基准 → 健康/观察/失效三档），
   接入 `daily_guard.py` 必跑步骤。
2. **P1-2 前视偏差治本（未做）** —— 同花顺概念成分无 `in_date/out_date` ⇒ 无法 PIT；
   申万 `index_member` / `index_member_all` **有**。可用申万行业题材重做一版对照，
   把「前视偏差到底值多少」量化出来（现在只有「绝对收益不可信」这一定性说法）。
   附带：`新股与次新股`（41/41 全是次新）建议从回测 universe 剔除 —— **目前仅停在建议层**。
3. **P2-3① `scripts/` 重复函数迁移（已起步）** —— 9 组逐字重复函数待迁入 `quant/backtest/`，
   挪动时须逐块回测对齐。
4. **README §9 遗留** —— P3-14（ATR 止损进 walk-forward 复测）、P3-15（`stage.py` 批量预取）、
   P3-16（`scripts/` 按用途分目录）。

---

## 17. 专家团优化建议 Round 5（2026-10-04）

> **与 Round 4 的区别**：Round 4 从「线上 vs 回测**口径**」切入（比对两份 JSON 找差异）；
> 本轮从**运行态**切入 —— 直接读 `data/live/heartbeat.jsonl`、`settlement.jsonl`、
> `.fingerprint` sidecar 与 `scripts/` 清单。因此本轮问题**全部**是
> 「系统已建成、但从未在交易日真正跑起来」才暴露出来的，不是纸面推演。
> 报告 `reports/expert-advice-round5-20261004.html`；
> 脚本 `scripts/build_expert_advice_r5_report.py`（数字全现算，纪律 22）。

### 17.0 执行状态

| 编号 | 事项 | 状态 |
|:--|:--|:--|
| P0-1 | 结算记录冻结（closed 行封存） | ✅ 已完成（自检锁 7 项） |
| P0-2 | 告警外推 Agent Mail + 独立看门狗 | ✅ 已完成（自检锁 9 项；邮箱外推待开通） |
| P1-1 | 上游内容合理性闸门 | ✅ 已完成（自检锁 25 项；已接入每日任务第二步） |
| P1-2 | 冻结覆盖扩展 | ✅ 已完成（自检锁 20 项；已补封 20 个产物） |
| P2-1 | 策略冻结期约定 | ✅ 已完成（纪律 27 + §18；`--check` 每日报样本进度） |
| P2-2 | 消息驱动题材发现指标 | ✅ 已完成（`scripts/news_discovery_metrics.py`，自检锁 17 项） |
| P2-3 | scripts 活性清单 | ✅ 已完成（`scripts/README.md` 机械生成 + 自检锁 16 项） |

**P0-2 落地说明（2026-10-04）**：新增 `daily_guard.py --watchdog` ——
**独立看门狗**，只判「今天是工作日、心跳今天却没更新过」。
与 `--check` 的分工是本项存在的**唯一理由**：`--check` 判「本轮是否 fail/漏跑」，
必须由主流水线**自己在最后一步**调用 ⇒ 主流水线整体没跑（自动化被停用 / 机器关机 /
半路中断）就**没有任何代码路径会报警**（监测者与被监测者是同一个进程）。
`--watchdog` 不依赖任何「本轮」状态、只读心跳最后活动时间，已放进**另一个独立自动化**
（`5ad33aa8`，每交易日 11:00，比主流水线的 09:00 晚 2h）。
- 判据刻意用**日期**而非小时数：小时阈值在**周一必然误报**（周五 09:00→周一 11:00 已隔 74h）。
- 用 **weekday(Mon~Fri)** 而非交易日历：主流水线在非交易日**也会跑**并把 6 步全记 `skip`，
  心跳照样更新 ⇒ 用日历反而引入新的耦合点。
- 判定写**独立文件** `data/live/watchdog.json`，**绝不写回 heartbeat** ——
  否则看门狗会「自己给自己续命」，把该报的断档掩盖掉。

★ **邮箱外推的实测更正（重要）**：原报告写「`daily_guard` docstring 的前提已过时
（Agent Mail 已连通）」，**实测结论要分两层**：
- Agent Mail **连接器**确实已连通；
- 但**邮箱本体尚未开通** —— 调 `GetMe` 返回 `{"_agentmail_meta":{"status":"not_bound"}}`，
  服务端提示「Agent 邮箱尚未开通，请引导用户在开通面板中完成开通」。

⇒ **邮件目前仍不可用**（原判断的结论对、理由错）。docstring 已按事实改写为
「连接器连通 / 邮箱未开通」；主自动化 prompt 本就写成「邮箱未开通则只在回复里高亮，
不要卡住」⇒ **回复本身即有效告警通道**，邮箱开通后该分支自动生效，脚本无需改动。

**P1-1 落地说明（2026-10-04）**：`scripts/check_data.py` 扩出**上游内容合理性闸门**
（`--upstream-only`，退出码 1 = 有问题，默认两段都跑）。
为什么必须有：`scan()` 只校验 `data/daily/*.json` 的 **OHLC**，`smoke.py` 只校验
theme_pick ↔ playbook 的**跨模块一致性**，**两者都不检查「上游数据本身是否合理」**
—— 真出过的事故：`ladder_20260930.json` 曾是 **0 涨停**的坏版本
（文件存在、能解析、字段齐全、**内容无效**），一路穿过所有步骤照常出报告。
`daily_guard` 解决「**没跑**」，解决不了「**跑了但喂进来的是坏数据**」。

| 类别 | 内容级判据 |
|:--|:--|
| `ladder` | `total_limit_up > 0`；且 `sum(limit_count)` / `sum(len(rows))` / `sum(board_distribution)` **三个独立来源**都等于 `total_limit_up` |
| `news` | 行数 > 0；`dedup_key` 去重比 ≥ `NEWS_DEDUP_MIN_RATIO`(0.5，实测基线 1.000)；无坏行 |
| `member` | `n_themes > 0` 且 == `len(themes)`；成分总数 > 0；无空概念 |
| `stages` | `stage` ∈ `STAGE_META`（**同源引用**，不重抄）；`buy_allowed` 与 `STAGE_META` 一致 |

★ 两个实测踩坑（都已加自检锁）：
1. news 文件名是 ISO `news_2026-09-30.jsonl`，其余是 8 位 `ladder_20260930.json`
   —— 第一版只认 8 位 ⇒ **news 被全部跳过**却仍显示 ✓（**静默漏检**）。
2. 必须排除 `.fingerprint` / `.pre-rerun.bak` 旁挂，否则会把备份当正式产物。

★ 职责边界（刻意不重叠，避免假警报）：本闸门**只管内容**；「文件在不在」是
`daily_guard`（漏跑）与 `check_freshness`（新鲜度）的职责。故 `stages` 这类
**按需生成**、并非每日产出的产物，在指定日期无文件时标 `[—] 不判` 而非报错
（实测 `stage_20260930.json` 本就不存在 —— 每日链路只在内存里算 stage，不落盘）。
★ 已接入每日自动化 `e4f5a7e4` 的**第二步第 3 项**（跑完 ladder+news 后、theme_pick 之前），
判定与登记规则写在该 prompt 里；`ladder` 不合格 ⇒ `limit_up = fail` 并停止。

**P1-2 落地说明（2026-10-04）**：`datahub/freeze.py` 的 `DEFAULT_TARGETS` 从 5 类扩到 10 类
—— 补上 `data/stages/`、`data/levels/`、`data/concepts/zhongjun_*`、`data/live/live_*`。
它们此前**完全在冻结之外**，同样会被「重跑已过去交易日」悄悄改写
（与 P0-2 的事故同源）；其中 **`live_<date>_<HHMM>.json` 是盘中快照、事后无法重建**，
价值最高，最不该被后来的重跑覆盖。
覆盖扩到 **28 个产物**（原 ~9），并 `--seal-scan` 一次性补封 20 个（内容未改动）。

本次不是「只加体检名单」，而是把**产出方一并接线**（否则新产物不会有指纹 ⇒
漂移检测恒为 0，等于没保护）：`stage.py` / `zhongjun_scan.py` / `levels.py` /
`low_absorb.py` / `live_today.py` 五处落盘全部改走 `frozen_write_json`，
被拒时打 stderr 保留旧内容。

★ 三个「改了但不生效」的坑（都已加自检锁）：
1. **`date_of()` 对 `zhongjun_PCB_20260930.json` 返回空串** —— 原实现是「取前缀后
   前 10 字符、剔非数字、取前 8 位」，`PCB_202609` 只剩 6 位 ⇒ 这些题材文件
   `is_sealed()` 恒为 False ⇒ **永远不被封存（静默漏保护）**。
   已改为「找文件名里**最后一个** 8 位数字组」（`live_20260930_1331` 取 `20260930`，正确）。
2. **`SKIP_MARKERS` 在本文件里重复定义了两次**，第二份静默覆盖第一份
   —— 改第一份不生效，正是「改了指纹以外的地方却没效果」的经典陷阱。已合并为一份。
3. **`live_*.json` 不能用 `frozen_write_text`** —— `.json` 的 `seal()`/`check()` 走
   `sha1_of_json_file`（**剔除 `generated_at`**），text 版记的是含它的整文件哈希
   ⇒ 两者口径不一致，`check` 会把**每一个** live 快照误报成「已漂移」。故用 json 版。

★ 让覆盖「活起来」：`daily_guard --check` 新增判据 **D. 冻结体系无内容漂移**
（`_freeze_drift()`）。只报 `drifted`、**不报** `unsealed` —— 后者在刚启用的目录上
每天都会出现，并入就会变成噪声（狼来了），反而淹掉真失败。
实测：篡改一个 sidecar 的 sha1 ⇒ `ALERT_NEEDED=1`（退出码 1）+ 写入 `ALERTS.md`；
还原后立即回到 `ALERT_NEEDED=0`。

**P0-1 落地说明（2026-10-04）**：新增 `datahub/freeze.py::frozen_write_jsonl_locked`——**分片锁定写入**，与 `frozen_write_json`（整文件哈希）刻意不同：
`settlement.jsonl` 每行一个主键（`playbook_date`）、行内状态随时间
`pending → open → closed` 推进，整文件哈希会把**正常推进**判成改写 ⇒ 结算永远停在第一天。
判据：`facts = {主键值: 该行已锁定事实的 sha1}`；新增主键放行 / 事实不变放行 /
事实变了或主键消失则**拒绝**。`LOCKED_FIELDS` **刻意不含 `status`**（状态推进必须放行），
只含成交与离场的**结果字段**。
★ 踩坑（当场发现并修复）：全 `pending` 日若落一个**空集哈希**，等首笔平仓时 facts
必然变化 ⇒ 被自己判成冲突 ⇒ **自锁死**。故 `locked_facts()` 在无 `closed` 行时
返回 `None`、调用方**不落键**（未锁定任何东西 = 首次平仓放行）。
★ 另一个 fail-closed 自检：`facts` 的键若不在 `rows` 主键里（键名写错）会**静默失效**，
故直接抛 `ValueError`。

**P0-1 实盘检验记录未受冻结保护。** `scripts/settle_playbook.py:220` 每次
`SETTLE_FILE.write_text(...)` **整体重写** `data/live/settlement.jsonl`，
而它**不在** P0-2 的 5 类冻结目标里。文件名后缀 `.jsonl` 暗示 append-only，
实际语义是「按 `playbook_date` 覆盖同一行」⇒ 一条已 `closed`（已有真实盈亏）的记录
会在后续任何一次重跑中被**静默改写**。而这是**整个项目唯一的实盘检验证据** ——
回测可以重跑，实盘不能。
→ 修法：按 `(playbook_date, ts_code)` 粒度冻结，`closed` 行写入即封存、
`pending/open` 允许随行情推进；复用 `datahub/freeze.py`，不引入第二套机制。

**P0-2 无人值守的监测盲区。** `heartbeat.jsonl` 只有 **1 次**运行记录
（`run_id=20261002T091046`），`ALERTS.md` **从未生成**。
`daily_guard --check` 的三条判据（步骤无 fail / 必跑步骤齐全 / 未超静默阈值）方向都对，
但**全部依赖有人来调用它**，而它自己被设计成由**同一个自动化**在结尾调用 ⇒
自动化被停用 / 机器关机 / 一整轮中断时，**没有任何代码路径会报警**。
★ `daily_guard` 的 docstring 写着「本机 Agent 邮箱当前未开通」——
**该前提已过时**：本会话 Agent Mail 连接器是连通的。
→ 修法：① 判定需告警时把 `ALERT:` 行经 Agent Mail 推送；② 另建**独立的**看门狗自动化，
只读 `heartbeat.json` 的 `updated_at`。独立性是关键 —— 主流水线整体挂掉时，
只有「另一个任务」才可能发现。

**P1-1 上游数据没有内容合理性闸门。** `check_data.py` 只校验 `data/daily/*.json`（1517 个）
的 OHLC；`smoke.py` 校验的是 theme_pick ↔ playbook 的**跨模块一致性**。
**两者都不检查「上游数据本身是否合理」** —— 而这正是真出过的事故：
`ladder_20260930.json` 曾是 **0 涨停**的坏版本（文件存在、能解析、字段齐全、内容无效），
一路穿过所有步骤照常出报告。`daily_guard` 解决的是「**没跑**」，
解决不了「**跑了但喂进来的是坏数据**」。
→ 修法：给 ladder（涨停数 >0）/ news（条数 >0、去重比 ≥ 阈值）/
member_snapshot（概念数、成分数 >0）/ stages（`stage` 字段在白名单内）各加内容级断言。

**P1-2 冻结覆盖不全。** 仍暴露在外：`data/stages/stage_*.json`、`data/levels/*.json`、
`data/concepts/zhongjun_*.json`、`data/live/live_*.json`。
→ 修法：补进 `DEFAULT_TARGETS` + `python -m datahub.freeze --seal-scan` 补封即可。
⚠️ `live_*.json` 是**盘中**产物、天然随交易时段更新，应比照 `news` 走「追加型」，
**不能**照搬「整文件拒绝」。

**P2-1 零实盘样本下已经做了 5 轮优化。** 结算显示 `n_closed = 0`、`n_pending = 5`
（执行日 20261008），计划书只落盘过 **1 个交易日**。而 Round 1~4 的优化全部依据回测 ——
在零实盘样本下继续调参，正是本项目自己已经证明过的危险动作
（「反复重选是负贡献」「网格扩容会涌现假冠军」）。
→ 建议设**策略冻结期**：积累到 N 笔实盘/影子盘样本前，只做工程与监控类改动。

**P2-2 消息驱动的价值指标可能选错（与用户初衷直接相关）。** 初衷是
「**因为政策/利好触发选股**」，但已有 A/B 实测是**用收益做指标**（6 配置 Δ 4 正 2 负、
无单调性 ⇒ 无统计证据）。可消息的价值本来就不该体现在**同样持有期的收益**上，
而该体现在「**更早发现题材**」。
→ 建议换指标：① 消息路径**独家率先发现**的题材占比；② 两路径发现同一题材的**天数差**分布；
③ 消息题材在「启动期」被选中的比例。三者都能复用 `backtest_news_driven.py`
已采集的双路径题材集合，**不需要新数据、不需要重跑回测**。
⚠️ 这样得到的是**题材发现能力**的结论，**不能**当收益证明；若测出不领先，
正确做法是如实记录「消息未带来题材发现优势」。

**P2-3 `scripts/` 里 46 个脚本没有「活性」标注。** 本次做冗余清理时，
靠人工 grep 引用才挡下两起误删。→ 建议加一行头部标记
（`# STATUS: active | historical`）或建 `scripts/README.md` 清单。
不改任何逻辑，但能让「能不能删」变成可查询的问题。

### ★ 顺带修掉两个真 bug（都是重跑/运行态才暴露的）

**① 测试里的日期硬编码 —— 会让自检必然误报**

`selftest.py` 的断言「freeze·当日改写放行」用 `artifact_date="20261003"` 当作「当日」——
**隔天它就变成了过去日**，被 `artifact_date < today` 的封存判据判成跨日改写
⇒ 本条**必然误报 FAIL**（2026-10-04 实测确认）。
已改为从系统时钟现取（`datetime.now().strftime("%Y%m%d")`）。
这是纪律 13「不许硬编码日期」在**测试**里的翻版 ——
测试同样只能有一个日期来源，就是系统时钟。纪律已补为 §7 第 26 条
（同批新增第 25 条「删除已入库产物前必查引用」）。

**② 报告文案指向一个不存在的文件 —— 改名没同步文案**

`build_playbook` 的「交付件溯源」块里写着，重写流水记录在
`reports/playbook_<date>.json.fingerprint.json` —— 这是 P0-2 **改名前的旧后缀**。
侧车文件早已改成 `.fingerprint`（**正因为** `.json` 结尾会被 `playbook_*.json` 这类
通配吞掉，才特意去掉的），但**报告里的提示文案没跟着改** ⇒
报告把用户指向一个根本不存在的路径。
本次是重跑计划书、比对 diff 时才发现的（又一类「只有运行态才暴露」的问题）。
已修 `build_playbook.py` 文案 + `datahub/freeze.py` 的模块 docstring，
并加自检锁：`build_playbook` 提示的后缀必须与 `freeze.SUFFIX` 逐字一致。

**自检** 521 → **531** 项（`_advice_r5_checks()` 8 项 + freeze 文案一致性锁 2 项；
前者含一条功能锁：报告里的心跳次数必须与 `heartbeat.jsonl` 现算一致）。

### 17.1 「执行全部建议」的进展（2026-10-04）

| 轮次 | 提交 | 内容 | 自检 |
|:--|:--|:--|:--|
| P0-1 | `2e3fab3` | 结算记录冻结（分片锁定写入）+ 堵住自锁死陷阱 | 531 → **541** |
| P0-2 | `c259eae` | 独立看门狗 `--watchdog` + 更正邮箱状态前提 + 新建自动化 `5ad33aa8` | 541 → **550** |
| P1-1 | `1612c56` | 上游内容合理性闸门 + 接入每日自动化第二步 | 550 → **574** |
| P1-2 | `1025959` | 冻结覆盖 5→10 类 + 五个产出方接线 + 告警并入漂移判定 | 574 → **597** |
| P2-1 | `28dc17e` | 策略冻结期（纪律 27 + §18 + `--check` 样本进度） | 597 → **607** |
| P2-2 | `b6c7f76` | 消息题材发现指标（`news_discovery_metrics.py` + 报告 §17.2） | 607 → **624** |
| P2-3 | 待提交 | `scripts/README.md` 活性清单（机械生成 + `--check` 一致性校验） | 624 → **640** |

**回归（P2-3 后）**：`selftest` **640/640**、`smoke` **32/32**、
`freeze --check` 28 个产物全部已封存且内容一致、
`check_data.py` 两段全绿、
`daily_guard --check` → `ALERT_NEEDED=0`（冻结漂移 0；策略冻结期 样本 0/20）。

★ 三项都在实现过程中**当场发现并修掉**一个「只有当它真的跑起来才暴露」的缺陷：
- P0-1：全 `pending` 日落**空集哈希**会让结算**永远无法前进**（自锁死）——
  要等首笔真实平仓才暴露，是**最坏的一类 bug**。
- P0-2：报告说「Agent Mail 已连通、docstring 前提过时」，实测**连接器连通但邮箱未开通**
  （`not_bound`）—— **纸面推演会得出错误的前提，必须实际调用一次**。
- P1-1：news 用 ISO 命名，闸门第一版只认 8 位 ⇒ **news 被全部跳过却仍显示 ✓**（静默漏检）。
- P1-2：`date_of()` 对 `zhongjun_<题材>_<date>.json` 返回空串 ⇒ 这些文件**永不被封存**
  （静默漏保护）；`SKIP_MARKERS` 重复定义两份 ⇒ 改第一份不生效。

---

### 17.2 P2-2 落地说明：消息**没有**题材发现优势（2026-10-04 实测）

> 脚本 `scripts/news_discovery_metrics.py` · 产物
> `data/backtest/news_discovery_metrics_20251001_20260930.json` ·
> 报告 `reports/news-discovery-20260930.html` ·
> 复用范围：`backtest_ab_tx.load_limits` 的涨停缓存 + `backtest_portfolio.load_themes_cached`
> 的板块缓存 + `data/news/backfill` 离线消息 ⇒ **不采集新数据、不重跑组合模拟**。

**为什么换指标**：收益维度的 A/B 实测是 6 配置 Δ(B−A) 4 正 2 负、无单调性
（**无统计证据**）。但消息的价值本来就不该只体现在「同样持有期的收益」上，
而该体现在「**更早发现题材**」。故换三个发现能力指标。

**窗口** 20251009~20260930（241 交易日，消息覆盖 114 日，政策题材 8 个）：

| 指标 | 结果 | 读法 |
|:--|:--|:--|
| ① 消息率先发现率 | **3/8 = 37.5%**（量价从未达标 1 个：银行） | 只在少数题材上先于量价 |
| ② 天数差（正=消息更快） | 中位 **−35 天**、领先 2 / 落后 5、极差 `[−103, +163]` | 消息普遍**跟着涨停跑** |
| ③ 消息命中时的早段率 | **131/174 = 75.3%**（首次命中口径 7/8） | 落地当下题材多在半程之内 |

**结论（必须连着口径读）**：消息**不是「发现器」**（窗口内首次出现普遍晚于量价），
更像「**对已在池内题材的早段确认信号**」。①② 与 ③ 不矛盾 —— 前者问
「这个题材量价是不是早就动过了」，后者问「消息落地的当下题材在不在早段」，
是**两个不同问题**。

★ **两个「只有当它真的跑起来才暴露」的缺陷（当场修掉）**：
1. `--ladder-min` **是空操作**（只写进 meta、没进计算）。更严重的是**默认值的选取**：
   `min_up=1` 时 **银行 / 证券 / 半导体** 几乎每天都有 1 家涨停 ⇒ 量价「必然」更早发现
   ⇒ ①② 退化成**同义反复**、系统性低估消息。改为默认 **3**（对齐线上 `min_limit`）
   并输出 `1/2/3/5` 的**敏感性表**（消息率先率 12.5% → 37.5%）。
   ⇒ **纪律 12 的延伸：发现类指标的结论强依赖「发现」的阈值，必须连着阈值一起报。**
2. ③ 的阶段桶误用了**按 `min_up` 过滤后**的涨停字典 ⇒ 1~2 家的题材被算成 0 家、
   整批落进「未启动」（`min_up=3` 时**启动期桶恒为 0**，看起来像「消息全在启动前命中」，
   极具欺骗性）。改为独立使用**原始**家数（`min_up=1`），并加自检回归锁。

**已知局限（与结论同读）**：③ 是 `stage` 的**降级代理**（离线缓存无「最高几板」数据）；
③ 用**当日收盘后**的涨停家数，消息发布时刻未纳入；回补通道 `major_news` 条数低于实盘
flash ⇒ 消息首次出现日**可能偏晚**（对本指标是不利方向）；题材粒度不对等
（政策题材含银行/证券等**宽行业**，与 40 个热门概念非同一粒度，天然偏向量价一侧）；
成分股前视偏差。**本指标为信息类，不参与选股排序（§18）。**

---

### 17.3 P2-3 落地说明：`scripts/` 活性清单改成**可校验**

> 生成器 `scripts/gen_scripts_index.py` · 产物 `scripts/README.md`
> （**机械生成，请勿手改**）· 校验 `gen_scripts_index.py --check`（不一致退 3）

**为什么是「生成 + 校验」而不是手写**：手写清单一定会漂移（本项目已有先例 ——
`FINDINGS.md §B` 里**曾**手写自检项数停在 521 项，而**当时**实际已 640 项）。所以清单被设计成
「**代码结构 + 文档收录**」的**纯函数**（刻意不含任何时间戳）⇒ 可以用 `--check`
做一致性校验，并由自检**当场**锁住（改了脚本不重跑生成器，`selftest` 就失败）。

**当前统计**（R6 全部建议执行后现算）：**50 个脚本 —— A 线上活跃 11 / B 工具活跃 39 / C 疑似孤儿 0**。
> ⚠️ 这行数字是**快照**。权威值以 `gen_scripts_index.py --check` 现算输出为准（该命令已并入 `daily_guard` 判据 E）。

| 档 | 判据 | 含义 |
|:--|:--|:--|
| A 线上活跃 | `DAILY_PIPELINE` 明列 ∨ 执行记录提及 ∨ 选股链路**代码**引用 | 删了**线上会坏** |
| B 工具活跃 | 被脚本互引 ∨ README·FINDINGS 收录 ∨ 自检覆盖 | 删了**丢可复现性** |
| C 疑似孤儿 | 以上全无 | 唯一「可考虑归档」的一档 |

★ **实现过程中修掉两个会让清单「看着对、其实错」的判定缺陷**：
1. **引用判定最初用「整文件文本搜索」** ⇒ 注释 / docstring 里随口一提就算依赖。
   实测 `selftest.py` 因此被判成「被 `datahub/` 引用」而上到 A 档（线上活跃），
   实际关系只是一句说明文字。改为 **AST 代码标记**（剔注释与 docstring，
   但**保留字符串常量** —— `importlib.spec_from_file_location("low_absorb", …)`
   与 `ROOT/"scripts"/"x.py"` 这两类真实依赖都藏在字符串里）。
2. **`auto`（自动化）命中过少** ⇒ `build_playbook` / `settle_playbook` /
   `snapshot_members` / `check_data` 全被漏判到 B 档。根因是
   **自动化提示词存在应用侧，仓库里只有「执行记录」**，记录未必逐个提到脚本名。
   改为**人为明列 `DAILY_PIPELINE`，每条附依据**（可审计），并加自检锁
   「明列的文件必须真实存在 + 每条必须带依据」。
3. **清单第一版展示「引用计数」** ⇒ 计数随**任何文档/脚本编辑**而变，清单被文档 churn
   拖着抖、自检天天报不一致，最后只能被迫放宽校验、清单重新变成摆设。
   改为**只展示「有没有」引用** ⇒ 清单只在**引用关系出现/消失**时变化。
   （实测：往 `README.md` 加一行不含脚本名的注释后，`--check` 仍通过。）

**已知局限（与清单同读）**：判的是「**有没有被引用**」，不是「有没有用」——
B 档里大量脚本是**实证结论的唯一产出方**（`overfit_test.py` 的 PBO/DSR、
`member_audit.py` 的前视偏差量化），删掉等于把结论的依据丢了；
**C 档也不等于可以删**（清单是必要证据不是充分证据）；`writes` 是粗粒度正则抽取；
`DAILY_PIPELINE` 人为维护、流水线增删脚本时必须同步改生成器。

---

## 19. 专家团优化建议 Round 6（2026-10-06）

> **与 Round 4 / 5 的区别**：Round 4 从「线上 vs 回测**口径**」切入；
> Round 5 从「**运行态**」切入（读 heartbeat / settlement / sidecar）。
> 本轮从「**代码库自身的静态一致性**」切入 —— 用 AST 扫描代码，
> 并**把全部校验闸门当场重跑一遍**，看「结论的载体」（测试 / 生成物 / 交付件）
> 有没有跟代码脱节。
>
> 报告 `reports/expert-advice-round6-20261006.html`；
> 脚本 `scripts/build_expert_advice_r6_report.py`（数字全现算，纪律 22；
> 闸门结果是**当场 subprocess 跑出来的**，不是抄历史结论）。

### 19.0 本轮最要紧的结论

**跑完全部 6 个闸门，发现 2 个是红的 —— 但两处红都不是策略问题**，
而是「**结论的载体跟代码脱了节**」：

| # | 现象 | 性质 | 状态 |
|:--|:--|:--|:--|
| ① | Round 5 交付件把「心跳 1 次」**封进静态 HTML**，`selftest` 又用「与现算相等」锁死 ⇒ 心跳涨到 3 次后**必然红** | 断言**选错了不变式** | ✅ 本轮已修 |
| ② | `scripts/README.md` 未随代码重跑（新增脚本 / 新增引用即失效）⇒ `gen_scripts_index --check` 红 | 生成物**未接入必跑闸门** | ✅ 本轮已修 |

⇒ 共同教训：前几轮都在审计「**策略与数据**」，这一轮审计的是「**闸门自己**」。
**闸门也需要被审计**，否则「全绿」只说明闸门没在测真东西。

### 19.1 本轮已修的两处工程回归（策略逻辑零改动）

1. **`scripts/selftest.py` 的 R5 心跳断言：相等 → 单调**
   - 原写法 `f"心跳只有 <b>{_n} 次</b>" in 报告正文`，其中 `_n` 是**现算**值、
     报告是**一次性写入的静态交付件** ⇒ 系统每跑一次就红一次。
   - 改为：从报告里解析出**封存的整数次数** `_rec`，断言 `_rec <= _n`
     （**快照不可能大于活计数器**，大于就说明数字是编的），并保留结构锁。
   - 新增**反向锁**：`★建议清单R6·R5 心跳断言保持单调（不得回退成 == 现算）`
     —— 防止将来有人「顺手改回去」把假红重新引入。
   - 同时新增自检规则：**冻结 / 一次性交付件不得嵌入会随运行增长的计数**；
     必须展示运行态数字时须写出「截至 <时间戳>」，且测试**只能断言单调性或结构**。

2. **`scripts/README.md` 活性清单重跑**
   - 现算 **50 个脚本：A 11 / B 39 / C 0**（R6 报告脚本自身已登记）。
   - 附带结论（已写进报告正文）：该清单是「代码结构 + 文档收录」的**纯函数**，
     因此**任何一次改动都可能让它失效** ⇒ 它必须进**必跑闸门**
     （建议与 `smoke` 同级登记进 `daily_guard`），否则天天要人工重跑。

**回归（R6 修完）**：`selftest` **656/656**、`smoke` **32/32**、
`check_freshness --date 20260930` 新鲜、
`gen_scripts_index --check` 一致、`freeze --check` 28 个产物全封存 / 漂移 0、
`daily_guard --check` → `ALERT_NEEDED=0`（策略冻结期 样本 0/20）。

### 19.2 待办建议（✅ 已全部执行 · 见 §19.4）

| 编号 | 事项 | 依据（位置） | 验收方式 | 状态 |
|:--|:--|:--|:--|:--|
| **P0-A** | `trade_cal` 窗口起点硬编码 `20260101` ⇒ **2027 年起基准日被静默冻结在 2026-12-31**（不报错） | `datahub/adapters/tushare_adapter.py:251,258`；调用点 `engine/daily_run.py:46,66`、`quant/limit_up/engine.py:37,43` | mock `today=20270104`，解析结果必须 ≠ 硬编码常量 | ✅ |
| **P0-B** | `data/freeze/conflicts.jsonl` 冲突记录**全是测试噪音** ⇒ 真实生产冲突被淹掉，运维信号失效 | `datahub/freeze.py` 无差别写冲突日志 | 加 `origin` 字段；跑完 selftest 后生产日志行数不变 | ✅ |
| **P1-C** | `build_live_report.py` **仍按 `st_mtime` 选输入** —— 同链路 `build_intraday_report.py` 已修（README P1-1），此处漏改 | `scripts/build_live_report.py:221-222` | 打乱 `live_*.json` 的 mtime，选中输入不变 | ✅ |
| **P1-D** | 「CLI 硬编码日期已清零」**口径被夸大**：锁里 `if '"--start"' in _line: continue` 显式跳过，实测 `--start` 族 **12 处**（其中 1 处在 `quant/`：`ma_timing.py:168`） | `scripts/selftest.py:1800` 附近 | 文档改口径 + 把「跳过」改成「豁免清单 + 防扩大断言」 | ✅ |
| **P1-E** | 4 处生产落盘绕过 `datahub.freeze`，不在 `DEFAULT_TARGETS` 覆盖内 | `quant/screen/candidate.py:289`、`engine/daily_run.py:126`、`datahub/registry.py:44`、`quant/gate/ma_timing.py:210` | `freeze --check` 产物数上升；同日重跑字节不变 | ✅ |
| **P2-F** | 排名并列无唯一 tiebreak（违反纪律 7） | `scripts/backtest_walkforward.py:374` | `PYTHONHASHSEED=1` 与 `=999` 两跑逐位一致 | ✅ |
| **P2-G** | `data/` **1.16 GB** + `artifacts/` 遗留文件未清理；`prune_cache --dry-run` 可释放 ≈ 0 MB ⇒ 体量在**单份大文件** | 当机测量 | 加清理规则；**清理前必须查引用**（纪律 25/26） | ✅ |
| **P2-H** | 3 处 `except Exception: pass` 静默形态（ST 名单 / `ths_daily` 回退 / 政策工具标签） | `quant/gate/ma_timing.py:187`、`quant/limit_up/stage.py:106`、`scripts/backfill_news.py:164` | 至少各加一行 note / 计数 | ✅ |
| **机制** | 机械生成物（`scripts/README.md`）**未接入必跑闸门** | R6 报告 §七 | 并入 `daily_guard --check` 判据 E | ✅ |

### 19.4 「执行全部建议」的落地记录（2026-10-06 同日）

> 用户要求「按顺序执行全部建议」。**未改动任何策略逻辑、参数或几何**
> （符合纪律 31 策略冻结期）。自检 **656 → 683** 项（`_r6_fix_checks()` 27 项）。

| 编号 | 落地方式 | 关键验收（实测） |
|:--|:--|:--|
| P0-A | 新增 `_cal_window(date)`（窗口 = `date` 回溯 90 天）+ `_assert_window()`（未来日 / 过期 >15 天**直接抛错**，把「静默返回旧日期」变成显式失败）；`_DATE_PREFIXES` 不变；探针改用 `PROBE_TRADE_DATE` 常量并把日历探针窗口也改为随当天移动 | `_cal_window("20270104")`→`20261006`、`("20280104")`→`20271006`（证明随年份移动，不是写死） |
| P0-B | `_conflict_log_for(p)` 按「产物是否在仓库内」路由：仓库内 → `conflicts.jsonl`；临时目录 → `conflicts-selftest.log`；记录加 `origin` 字段；`--conflicts` 只读生产日志并报告隔离条数 | 跑完 `selftest` 后**生产日志 0 → 0 行**（测试日志 +7），269 条历史噪音已迁移隔离 |
| P1-C | 新增 `_live_key`（日期+时分+文件名）与 `_pick_live(report_date)`；删除 `st_mtime` 排序 | 反转全部 `live_*.json` 的 mtime 后仍选中 `live_20260930_1756.json`（与修复前一致） |
| P1-D | `continue` 静默跳过 → **显式豁免清单** `_EXEMPT_START`（12 条，逐条注明「研究窗口」）+ 新断言「实测处数 == 清单处数」 | 实测 12 处 == 清单 12 处；新增任一处即失败 |
| P1-E | `candidate.py` / `daily_run.py` / `ma_timing.py` 改 `frozen_write_json` 并加 `--force-refreeze`；`DEFAULT_TARGETS` 新增 3 个**日期命名** glob（`[0-9]` 字符类，刻意不命中 `ma_timing_fwd10.json`）；新增 `EXCLUDED_TARGETS` 显式声明 `logs/connector_health_*.json` 不冻结的理由 | `freeze --check` 产物 **28 → 30**，全部已封存、漂移 **0**（补封 2 个） |
| P2-F | `key=chosen.count, reverse=True` → `key=lambda c: (-chosen.count(c), c)` | 键在逆序数据下重算结果一致 |
| P2-G | `prune_cache.py` 新增 `--artifacts` / `--older-than` 模式：**默认 dry-run**、`_referenced_names()` 查引用（纪律 26）、保护 `before- / .bak / .pre-` | 实测 `artifacts/` **40 条目 → 9 条**（释放 0.8 MB）；被报告引用的 `_gate_test.py`、`settlement.before-p01*.jsonl` 等**全部保留** |
| P2-H | 3 处 `except Exception: pass` → stderr 告警 + `_FALLBACKS` 计数（降级必须留痕） | 全仓 `except …: pass` = **0**（只豁免 2 个测试用文件）；3 处均带 `_FALLBACKS` |
| 机制 | `gen_scripts_index --check` 并入 `daily_guard --check` **判据 E**（**不新增流水线步骤、不动应用侧自动化提示词**，却拿到「必跑 + 看门狗保护」语义），失败即 `problems`（fail-closed） | `daily_guard --check` → `ALERT_NEEDED=0`，且输出「清单与代码一致」 |

**回归（执行全部建议后）**：`selftest` **683/683**、`smoke` **32/32**、
`check_freshness --date 20260930` 新鲜、`check_data --upstream-only` 四类全通过、
`gen_scripts_index --check` 一致、`freeze --check` **30** 个产物全封存 / 漂移 0、
`daily_guard --check` → `ALERT_NEEDED=0`（清单与代码一致；策略冻结期 样本 0/20）。

★ 执行过程中**新增**的两点认识：
- **「豁免必须是清单」这条纪律对冻结对象同样适用** ⇒ 新增 `EXCLUDED_TARGETS`，
  把「为什么 `logs/connector_health_*.json` 不冻结」写成理由，而不是静默不加。
- **「闸门接得进哪里」比「有没有闸门」更关键**：清单校验最终**没有**新增流水线步骤，
  而是并进 `daily_guard --check` —— 因为新增步骤要改**应用侧的自动化提示词**，
  而 `--check` 本来就是必跑且受看门狗保护的。

### 19.3 已知局限（必须如实写）

- 本轮**未改动任何策略逻辑、参数或几何**；19.2 的建议已于同日全部执行（见 §19.4）。
- **P0-A 的「2027 年起基准日冻结」是代码语义推断**，修复把「静默返回旧日期」改成了
  **显式抛错**；但「2027 年首次运行时的真实表现」仍未实测（无法把系统时钟推到 2027）——
  现在能保证的是：**若窗口逻辑再次被写死年份，会立刻抛错而不是静默**。
- **P0-B 的「历史记录全来自测试」是对现存记录的实测统计**（迁移前 269 条 / 生产 0 条），
  不代表将来生产不会冲突；隔离后生产日志重新变得可信，但**尚未积累真实样本**。
- **P1-C 的修复用「打乱 mtime」做了实测复现**（选出的输入不变），但「生产环境真的会
  因 checkout/解压打乱 mtime 到致错程度」仍是**机制性推断**。
- **P1-D 的 12 处 `--start` 日期默认值不全是缺陷** —— 研究窗口固定是**有意设计**；
  本条的落地是「**口径写准 + 豁免成清单**」，**不是**把它们改成动态。
- **P2-G 的体积数字是当机快照**，会随使用变化。`--artifacts` 清理**已执行一次**
  （40 条目 → 9 条）；后续仍需人工定期跑（**没有**做成自动化任务 —— 清理属「破坏性动作」，
  不适合无人值守自动执行）。
- **P1-E 的 3 处落盘点已接入冻结，但 `reports/candidates_*.json` 目前尚不存在**
  （`candidate.py` 需显式指定题材才会跑）⇒ 该 glob 的保护**尚未被真实数据验证过**。
- 「代码内 8 位日期字面量 196 处」为 **AST 统计**（已剔 docstring / 注释），
  其中 `build_evidence.py`（专家团证据登记表）占绝大比例 —— 属**一次性脚本**，
  按纪律 23 建议归档；`selftest.py` 的属测试夹具（合理）。

---

## 20. 专家团优化建议 Round 7（2026-10-06）—— 缺陷审计

> **视角**：**闸门可证伪性**（故意改坏东西，看闸门会不会红）+ **冻结覆盖率反查**
> （哪些产物既不冻结、也没被显式豁免）。与 R4（口径）/ R5（运行态）/ R6（静态一致性）
> **刻意不重叠**。
> 交付件 `reports/expert-advice-round7-20261006.html`；生成器
> `scripts/build_expert_advice_r7_report.py`（正文数字**全部现算**，纪律 22）。
> ★ **本轮是只读审计**：未改动任何代码 / 配置 / 产物。

### 20.0 本轮最要紧的两条

1. **清单闸门的输入范围没有界定 ⇒ 假红 + 跨副本不可复现**（R7-1，P1）
   `scripts/gen_scripts_index.py` 的 `SKIP_DIRS` 不含 `artifacts/`（也不含 `logs/`、`tmp/`）。
   而本项目惯例正是「临时脚本与日志一律写 `artifacts/`」⇒ **每做一次审计，就会让
   `gen_scripts_index --check` 退出码变 3、`daily_guard --check` 报 `ALERT_NEEDED=1`
   并写 `data/live/ALERTS.md`** —— 触发条件与「代码是否真的坏了」**无关**
   （纪律 32：假红比没红更危险，它会训练人「红是正常的」）。
   二次伤害：`artifacts/` 在 `.gitignore` 里 ⇒ 新克隆里该目录不存在 ⇒
   生成结果与已提交版不同 ⇒ **同一个提交在别的副本上必然红**。
   实测：在 `artifacts/` 放一个 `.py` 后，生成结果里出现
   `<sub>artifacts/r7_probe.py、scripts/gen_scripts_index.py</sub>`。

2. **结算台账有封条，但没有读的人**（R7-2，P0）
   `frozen_write_jsonl_locked` 只解决了**写入侧**（R5 的 P0-1：不再被静默改写）；
   而 `data/live/settlement.jsonl` 既不匹配 `data/live/live_*.json`、也没单列进
   `DEFAULT_TARGETS` ⇒ `freeze --check` 与 `daily_guard` 判据 D（两者走同一个
   `check()`）**都扫不到它**。
   后果：sidecar 丢失 / 主键集被改 / 文件被外部截断，**「30 个产物全封存 / 漂移 0」
   这个每天都报的数字都不会变**（纪律 30）。

### 20.1 完整清单（10 条）

| 编号 | 事项 | 级别 | 关键证据（实测） |
|:--|:--|:--|:--|
| **R7-1** | 清单生成器把 gitignore 的 `artifacts/` 纳入扫描 | **P1** | `--check` 退 3、`ALERT_NEEDED=1`；且跨副本不可复现 |
| **R7-2** | 结算台账无读取侧体检 | **P0** | `freeze --check` 扫 30 个产物，**不含** `settlement.jsonl` |
| **R7-6** | 费率常量三处独立定义，未引用 `config/fees.py` | **P1** | 真实佣金万分之 0.854 + 最低 5 元 vs 回测写死万分之 2.5 |
| **R7-3** | 25 个 HTML 交付件既不冻结、也未在豁免清单声明 | P2 | 覆盖率反查：冻结 30 / 显式豁免 0 / 未覆盖 702 |
| **R7-4** | `data/intraday/` 的排除只存在于 `SKIP_MARKERS` 子串里 | P2 | P1-E 的 4 个落盘点里没有 `intraday.py:358` |
| **R7-5** | `SKIP_MARKERS` 的 `".fingerprint."` 项**永不命中** | P3 | sidecar 真实后缀是 `.fingerprint`（无尾点） |
| **R7-7** | `orderflow` 的「线上当前」基准 `max_hold=60`，线上 120 | P2 | 上限咬合率 2.2%（n=41,520）⇒ 约 913 笔受影响 |
| **R7-8** | `selftest.py` 无 `argparse` ⇒ `--help` 会跑完整套 | P2 | 实测 `--help` 退出码 1 且真的跑完了全套 |
| **R7-9** | 47 处静态告警，其中 1 处疑似「报告少渲染一句口径」 | P3 | `build_portfolio_report.py:214-215` 的 `all_nostop`/`all_uprg` 从未被渲染 |
| **R7-10** | 库模块进度输出走 stdout（分层统计） | P3 | AST：共 N 处，其中 CLI 入口 M 处、真正库函数 K 处 |

**费率口径量化**（沪市，单边滑点 0.15%）：单笔 5,000 元 → 真实往返 **0.5520%**
vs 回测 **0.4000%**（回测**低估** +0.1520pp）；单笔 ≥58,548 元 → 真实 **0.3691%**
vs 回测 0.4000%（回测**高估** −0.0309pp）。**方向随金额翻转**，交叉点约 **2 万元**。
线上一律 `--capital 0`（不考虑本金）⇒ 单笔金额未定 ⇒ **现在无法判断回测偏差的方向**。

### 20.2 本轮被实测推翻的 3 个怀疑（必须如实记录）

> 审计的价值一半在于**没有**坐实什么。只报坐实的问题、不报排除掉的，
> 会让读者以为「没写的就没查过」。

1. **「4 处 `subprocess.run` 没有 `timeout=`」→ 不成立**
   （`timeout=` 写在多行调用的**下一行**，我最初用 grep 只看到参数列表前半截就下了结论）。
   改用 AST 逐调用检查 `keywords` 后：**全仓无 timeout 的子进程调用 = 0 处**。
   ⇒ 教训：**用 grep 断言行不可靠，行尾截断会造出假发现。**
2. **「`SKIP_MARKERS` 的 `"bak"` 会误伤 `backtest_*.json`」→ 不成立**
   （`"bak"` ⊄ `"backtest"`，且 `p.name` 只取文件名、不含目录名）。
   当前被跳过的 3 个文件全是 `*.pre-rerun.bak.*` 备份 —— **正该跳过**（纪律 23）。
3. **「`data/intraday/` 是漏接线的 bug」→ 部分不成立**
   R6 已把它记为「盘中件、按设计排除」；真正的问题是**这个排除只存在于一个子串标记里，
   不在豁免清单里** ⇒ R7-4 的措辞从「漏接线」降级为「豁免没有清单化」。

### 20.3 已知局限（必须如实写）

- **方法射程**：本轮用工具链（`pyflakes` / AST / 覆盖率反查 / 闸门证伪）能发现的是
  **结构性**缺陷。**策略逻辑本身的错误不在这套方法的射程内**；且纪律 31 处于策略冻结期，
  本轮未做任何参数检验。
- **R7-2 的严重性是机制推断，不是事故取证**：没有真的构造一次「台账被改而体检没报」的事故。
  依据是可复核的静态事实（`check()` 只扫 `DEFAULT_TARGETS`、台账不在其中），
  但「多久会真的发生一次」无法估计。
- **R7-6 的偏差方向不可判定**：`--capital 0` 是设计选择（只给价位与风险距离），
  因此在用户给出实际单笔规模前，**无法说回测偏乐观还是偏保守**；只给对照，不给方向。
- **R7-7 的影响是量级估计**：2.2% 的咬合率取自既有回测结果文件；该文件口径若变需重跑。
- **本轮没有执行任何建议**，因此「修完是否真解决」尚未验证 ——
  落地时每条都必须带一条**可证伪**的验收（见报告第八节末列）。

---

## 21. 项目梳理与工程卫生（2026-10-14）—— 对照 R7 建议落地

> **触发**：用户「扫描整理项目，参考专家团建议，删除无用文件，修复各bug，更新文档及注释」。
> **范围**：**工程卫生**为主。除 §21.4 的 R7-7（回测脚本兜底持有期的同源引用）外，
> **未改动任何策略参数 / 选股逻辑 / 闸门阈值**；**未擅自改写任何已交付的研究结论**。
> **验收（全绿）**：`selftest` **944/944** ｜ `smoke --date 20261013` **32/32** ｜
> `gen_scripts_index --check` ✓（71 脚本 A12/B59/C0）｜ `daily_guard --check` **ALERT_NEEDED=0** ｜
> `check_data --upstream-only --date 20261014` 四类 ✓ ｜ 全仓 `pyflakes` **61 → 2**
> （剩余 2 条是 `quant/limit_up/zhongjun_scan.py:30` 的**有意再导出**，带 `# noqa: E402,F401`）。
> ★ 说明：`smoke --date 20261014` 会退 1，原因是**当日 playbook / ladder 尚未生成**
> （流水线每日 09:00 跑的是「上一交易日」），属数据条件、非代码回归。

### 21.1 R7 十条建议的落地状态

| 编号 | 级别 | 2026-10-14 状态 |
|:--|:--|:--|
| R7-1 | **P1** | ✅ **已修** —— `gen_scripts_index.SKIP_DIRS` 补 `artifacts/ logs/ tmp/`（§21.2-4） |
| R7-2 | **P0** | ⬜ 未动（结算台账缺读取侧体检） |
| R7-3 | P2 | ⬜ 未动（25 个 HTML 交付件未冻结 / 未在任何豁免清单里声明） |
| R7-4 | P2 | ⬜ 未动（`data/intraday/` 的排除只存在于 `SKIP_MARKERS` 子串里） |
| R7-5 | P3 | ⛔ **建议本身被实测推翻** —— 该标记并非死规则（§21.3-1） |
| R7-6 | **P1** | ⬜ 未动（费率常量三处独立定义） |
| R7-7 | P2 | ✅ **已修**（§21.4） |
| R7-8 | P2 | ✅ **已修** —— `selftest.py` 支持 `--help`（退 0、不跑检查）/ 未知参数退 2 |
| R7-9 | P3 | ✅ **已修** —— 静态告警 61→2；两处「死变量 ⇒ 报告漏渲染」补上 |
| R7-10 | P3 | ⬜ 未动（库模块进度输出走 stdout） |

### 21.2 本轮修复的缺陷（逐条含验收）

1. **两处「死变量 ⇒ 报告少渲染一句口径」（R7-9 的后半）**
   - `scripts/build_portfolio_report.py`：`all_nostop` / `all_uprg` 算完**从未被渲染**，
     而正文那句「正收益配置**全部**满足两个条件」是**手写死的**。改为**现算**并渲染成
     `不设止损 8/8、开环境开关（up+range）8/8`（纪律 20：结论必须可证伪）。
     离线用 `render()` 校验：`<h2>` 数仍为 10、6 个关键字齐备、新句子正确渲染。
   - `scripts/audit_label_sources.py`：`pick_html` 算完从未被渲染（连带 `pick = d["theme_pick"]`
     成了死读）。已在「二、实测冲突」之后补上「当前线上解析出的题材（ladder ∪ 消息）」一节。
2. **静态告警 61 → 2**：15 处冗余导入、7 处多余 `f` 前缀、20+ 处死变量，覆盖 30 个脚本。
   死变量不是机械删除 —— 其中两处（上一条）实为**漏渲染**，已按「补上口径」处理。
3. **`scripts/build_sample_ledger.py` 的自检判据锁了死代码**（§21.3-2），判据改为锁意图。
4. **R7-1 清单闸门的输入范围** —— `SKIP_DIRS` 漏 `artifacts/ logs/ tmp/`（三者都在 `.gitignore` 里）。
   **实测确有其事**：修前生成的 `scripts/README.md` 把两个脚本的引用方记成
   `artifacts/probe_gap_pen.py、artifacts/probe_gap_study.py` —— **已 gitignore 的临时脚本**
   ⇒ 新克隆里这些文件根本不存在 ⇒ 同一个提交在别的副本上必然 `--check` 报红。
   修后引用方换回真实仓库文件（`scripts/build_feasible_gate_report.py`、`scripts/selftest.py` 等），
   分级未变（A12 / B59 / C0）。
5. **R7-8：`selftest.py` 的参数处理** —— 此前**任何**参数（含 `--help`）都被静默忽略、
   随后照跑完整套（4500+ 行）。现在 `--help/-h` 只打印用法并退 0；未知参数退 2
   （正面回应 R7 引用的「不得静默忽略参数」）。
6. **`scripts/backtest_orderflow.py` 的 `MAX_HOLD` 同源引用** —— 见 §21.4。

### 21.3 本轮被实测推翻的怀疑（如实记录）

1. **R7-5「`SKIP_MARKERS` 的 `".fingerprint."` 永不命中 / 是死规则」→ 不成立。**
   实测该标记**命中 2 个文件**：`reports/playbook_20261012.json.fingerprint.pre-rerun.bak`、
   `reports/theme_pick_20261012.json.fingerprint.pre-rerun.bak` —— 即
   `*.fingerprint.pre-rerun.bak` 这一形态（R7 当时只考虑了三段式的 `X.json.fingerprint`，
   而 `*.pre-rerun.bak` 侧车恰恰是**四段式**）。
   它与 `bak` / `pre-rerun` 两个标记**同时命中**，所以「删掉它不改变行为」成立，
   但「它永不命中」不成立 ⇒ **保留该标记**（一个当前冗余的封条，可能在文件形态变化后
   变成唯一拦得住的那一道）。
2. **`build_sample_ledger.py` 的自检判据锁的是「一行写法」而不是「一件事」。**
   原判据要求字面量 `from scripts.daily_guard import SAMPLE_TARGET`；但该常量在台账里
   **从未被使用**（台账取 `sample_progress()["target"]`，本身已经同源）⇒ 清理死导入后
   判据立刻「假红」。已把判据改为**锁意图**：
   `from scripts.daily_guard import …` ∧ `sample_progress()` 真的被调用 ∧ 无 `SAMPLE_TARGET = 20`。
   ⇒ 教训（并入纪律 45②/46）：**断言不要锁某一行写法，要锁「这件事是否成立」**。

### 21.4 R7-7：`orderflow` 的「A 线上当前」基准用错了兜底持有期（已修 + 代价）

**是什么。** `scripts/backtest_orderflow.py` 写死 `MAX_HOLD = 60`，而线上是
`quant/screen/levels.MAX_HOLD_DAYS = 120`。待办 #13「回测兜底持有与线上同源」
当年**只改了 `backtest_plan_portfolio.py`、漏了本脚本** ⇒ 那个自称「A 线上当前口径」的基准
一直不是线上口径，且**没有任何断言看管** —— 正是同源引用纪律要防的形态。

**实测影响**（同一窗口 20240102–20261009、同一批 **41,609** 笔成交，**只换** `max_hold`）：

| A 基准 | 算术均值 | 中位 | 胜率 | 平均持仓 |
|:--|--:|--:|--:|--:|
| `max_hold=60`（修前） | +0.142% | +5.14% | 61.1% | 32.0 日 |
| `max_hold=120`（修后・线上同源） | **+0.332%** | **+6.25%** | **64.8%** | 42.7 日 |

⇒ 比 R7-7 按「上限咬合率 2.2%」给的估计**大一个量级**：本策略平均持仓本来就长（30~40 日），
60 日兜底咬得很紧，不是边角情形。

**修后全网格复核**（同一窗口，`default_cfgs()` 16 个配置全跑；
候选 62,223 / 成交 41,609 / 成交率一律 66.9%；
原始数据 `artifacts/of_grid_after.json`，探针 `artifacts/r7_7_full_grid.py`）：

| 配置 | 算术均值 | 中位 | 胜率 | 平均持仓 |
|:--|--:|--:|--:|--:|
| **A 线上当前（两段 1.8/3.5，结构止损）** | **+0.332%** | +6.25% | 64.8% | 42.7 日 |
| B 全仓止盈@1.8 + 结构止损(≈1ATR) | +0.117% | +4.74% | 77.6% | 25.2 日 |
| C 全仓止盈@1.8 + 止损1.5ATR | −0.392% | +2.93% | 54.2% | 6.1 日 |
| D 全仓止盈@1.8 + 止损2.4ATR | −0.464% | +3.90% | 63.2% | 9.9 日 |
| E 全仓止盈@1.8 + 止损3.0ATR | −0.444% | +4.19% | 67.5% | 12.7 日 |
| F 全仓止盈@1.8 + 止损4.0ATR | −0.370% | +4.48% | 72.4% | 17.2 日 |
| G 全仓止盈@1.8 + 无止损 | **+0.689%** | +4.84% | 80.2% | 32.8 日 |
| H 两段1.8/3.5 + 止损3.0ATR | −0.432% | +3.29% | 51.8% | 22.6 日 |
| I 两段1.8/3.5 + 无止损 | **+0.987%** | +6.52% | 68.2% | 54.3 日 |
| J 止盈@1.8 + 止损4ATR + 最长20日 | −0.244% | +3.73% | 63.5% | 10.2 日 |
| K 止盈@1.8 + 无止损 + 最长20日 | −0.173% | +3.75% | 63.9% | 11.0 日 |
| L 止盈@1.8 + 无止损 + 最长40日 | −0.048% | +4.30% | 70.4% | 17.5 日 |
| M 止盈@2.5 + 止损4ATR + 最长20日 | −0.170% | +3.50% | 55.2% | 12.5 日 |
| N 两段1.8/3.5 + 止损4ATR + 最长40日 | −0.435% | +3.32% | 56.1% | 22.1 日 |
| [对照] 同批样本·成交日开盘价进场 | −0.429% | +3.62% | 78.3% | 32.8 日 |
| [对照] 全样本·T+1 开盘市价进场 | +0.457% | +2.84% | 79.5% | 22.7 日 |

**★ 必须交代的连带后果（纪律 49：不能只报好的一头）。**

1. 改完后 A~I 与两个对照的兜底持有全部由 60 → 120，**§2.7 那张表需要重述**。
2. **更要紧的是：§2.7 的表在修之前就已经不可复现。** 现行代码 + `max_hold=60` 给出的是
   `+0.142% / 中位 +5.14% / 胜率 61.1% / 均持 32.0 日`，而 §2.7 表里 A 行写的是
   `−0.38% / −1.74% / 37.8% / 9.5 日` —— **连符号与量级都不同**，不是窗口差异能解释的
   （两次运行的候选数与成交数只差 0.3%：62,223 / 41,609 vs 62,033 / 41,520）。
   ⇒ 差异应来自 2026-09-30 之后对**离场口径/止损判定**的修订；**本轮未做逐版二分**，
   因此**不臆断原因**。
3. ⇒ 顺带一条**尚待复核**的结论风险：在现行代码下，「A 线上当前」的均值在 A~N 里排**第 3**
   （仅次于 I +0.987%、G +0.689%），**§2.7 那句「线上当前的参数是这张网格里最差的组合之一」
   在新数字下不成立**。本轮**不擅自改写**该结论 —— 只登记，不动原文。

**待办（新登记，见 §9 第 19 条）**：重跑 `backtest_orderflow.py` 全网格 → 复核 §2.7 的文字与
表格（含上面那句「最差组合之一」是否仍成立）→ **显式重述**，不做静默替换。

### 21.5 「删除无用文件」的核查结论：**没有可安全删除的**

逐项实测，避免「看起来像垃圾就删」：

- `scripts/prune_cache.py` dry-run：**预计释放 0.0 MB**（`marketx_ / market_ / limits_` 三族各只有 1 份，无可去重）。
- 全仓 `__pycache__` = **0 个**；`*.orig / *.rej / *.tmp / *.old / *.swp / *~` = **0 个**。
- `reports/` 的 48 个 `.fingerprint` sidecar：**全部有基文件**，孤儿 sidecar = **0 个**。
- 唯一后缀可疑项是 **8 个 `*.pre-rerun.bak*`** —— `§9` 的保留策略**明文刻意保留**
  （P0-1 取证，冻结模块 `SKIP_MARKERS` 专门跳过）。**不动。**
- `artifacts/`（已 gitignore 的本地取证）与 `reports/live-action-*.html`（已被 `engine.pick`
  取代的历史归档）：**保留**（前者是纪律明令保留项，后者是历史沿革的一部分）。
- 本轮产生的日志（`logs/`）与探针（`artifacts/r7_7_*.py|json|log`）：保留，属本次验收取证。
- **`MEMORY.md` 超注入上限**：已压缩（18.2 KB → 16.1 KB，条目 1–58 完整保留），
  详细版归档到 `.workbuddy/memory/archive/MEMORY-verbose-20261014.md`；同时**补入 3 条新硬事实**
  （`market_moment()` 是纯钟点判据、与数据可用性脱钩；`pick.run()` ≠ `pick.main()`（落盘在 `main`）；
  当日舆情的「追加去重」刷新是安全操作）。

### 21.6 本节未做的事（边界）

- 未动 R7-2 / R7-3 / R7-4 / R7-6 / R7-10（都需改机制或改清单，属独立工作项）。
- 未做任何策略参数检验；§2.7 的原文与研究结论**一字未改**（只登记待复核）。
- `scripts/` 的 59 条卫生告警（B 类）**仍无闸门看管**。本轮把其中**静态可查**的那部分
  （`pyflakes`）清到 2 条，但**没有**把它接进 `daily_guard --check` —— 那个缺口仍在。

---

## 23. 系统功能改动汇总（2026-10-23）

**(1) 数据新鲜度修复 —— 一体化改造遗漏补全**
10-22 一体化改造（`daily_panorama.py` 替代旧六步）漏掉了 4 个每日步骤，导致梯队/快照停更（实测落后 3 天）。已在 `daily_panorama.py` 内嵌补回：⓪ 涨停梯队（`limit_up.engine`）+ 成分快照（`snapshot_members`）+ ①½ 挂单计划书（`build_playbook`），smoke 端到端断言恢复 32/32。数据新鲜度已对齐到「最近完成交易日」。

**(2) 题材映射全量扩充（DOMAIN_MAP 10→130 领域，128 题材，分三批）**
- **批0/1（政策 P0/P1/P2）**：低空经济、并购重组、人工智能、数据要素、商业航天、氢能源、储能、创新药、信创、国企改革、固态电池、机器人、养老、粮食、军工、跨境电商、旅游、辅助生殖。
- **批2（算力硬件 + AI）**：存储芯片、汽车芯片、第三代半导体、光刻机、光刻胶、先进封装、半导体设备、PCB、MLCC、超级电容、铜箔、光纤、5G、6G、铜缆高速连接、云计算、液冷服务器、机器视觉、CPO(光模块)。
- **批3（新能源 + 军工）**：特高压、智能电网、光伏设备、风电、核电、可控核聚变、绿色电力、锂电池、钠离子电池、钒电池、钙钛矿电池、HJT电池、BC电池、军民融合、航空发动机、大飞机、海工装备、军工电子、毫米波雷达。
- **批4（消费/金融/基建/医药/金属/化工等）**：白酒、猪肉、预制菜、免税店、影视、游戏、体育、白电、智能家居、化妆品、智能穿戴、宠物经济、IP经济(谷子经济)、保险、多元金融、互联网金融、数字货币、跨境支付、基础建设、PPP、装配式建筑、一带一路、减肥药、CRO、基因测序、中药、医疗器械、医疗服务、医美、生猪养殖、航运、冷链物流、碳交易、垃圾分类、稀土永磁、黄金、磷化工、氟化工、有机硅、钛白粉、培育钻石、碳纤维、石墨烯、PEEK、工业母机、3D打印、无人驾驶、一体化压铸、元宇宙、量子科技、数字孪生、车联网、Web3.0、网络安全、智慧政务、区块链、AI手机、AI眼镜、OLED、MiniLED、MicroLED、柔性屏、无线耳机。
- 题材名均经 `find_ths_index` + `resolve_pinned` 四判据机器校验；未命中独立指数的用**别名归父题材**（HBM→存储、碳化硅/氮化镓→第三代、覆铜板→PCB、IGBT→汽车芯片、鸡肉→生猪养殖、稀土/钨/锂矿→稀土永磁、智能驾驶→无人驾驶、车路云→车联网、折叠屏→柔性屏等）。触发词零重复。

**(3) LLM 兜底 + 交叉验证（默认开启）**
- 新建 `quant/news/llm_judge.py`（OpenAI 兼容，DeepSeek，key 走 `~/.llm_api_key`，无 key 优雅降级）。
- 兜底：关键词匹配不到的政策消息用 LLM 判利好板块（`llm_discovered`，只展示、未回测、不进闸门）。
- 交叉验证：关键词已分类消息也用 LLM 复核，只提示「分歧」（`llm_crosscheck`）。
- 同新闻去重：`llm_cache` 按 dedup_key 缓存，跨日期复用省 token。
- 常规公开市场操作（逆回购/MLF）过滤，避免 LLM 把日常操作捞回提示。

**(4) 隔夜外盘信号（只提示、不改买区/选股）**
`quant/news/overnight_global.py`：读昨夜纳指/标普/道指/恒生/富时A50。验证（954 交易日）纳指隔夜跌 >2% → A股次日低开概率 91%、平均 -0.65%（皮尔逊 r=0.196）。阈值：纳指跌>2% 或恒生跌>3% 强提示，推送「🌐 外盘信号」。

**(5) 盘中近似题材梯队（龙头/梯队/中军）**
`engine.pick.live_theme_ladder()`：实时涨停名单 + 40 池 + THS_VERIFIED 全部题材（现 128 个）静态成分，**贪心去重**（每只涨停股只归「当前最强、且它属于」的题材，识别「行情激活的标签」），输出龙头（最高板）+ 梯队（涨停家数/次高板/首板）+ 中军（复用 `zhongjun.py` 口径）。只统计涨停股+权重票、排除不涨停跟风垃圾股。落盘 `live_theme_ladder` 进 pick JSON，推送展示。

**(6) 心跳链路接通**
`daily_panorama.py` 内联心跳登记（`_hb_begin/_hb/_hb_check`），`REQUIRED_STEPS` 对齐一体化（pick/fetch/analyze/report）；连带修复 `regime.moment` 透传 bug（台账结算此前恒不执行）。

**(7) 全面利好信号（舆情从「政策」扩到「全面舆情」）**
`_is_policy_positive` 新增「行业景气信号」通道：券商/机构研报上调 + 景气词（上调/看好/目标价/订单饱满/持续放量/扩产/涨价/提价/中标/订单/业绩预增/技术突破/量产/放量/供不应求…），**必须命中题材词**才放行（控制噪声），只作弱驱动（strong=False，不豁免涨停确认）。★ 修正 `_FOREIGN_SUBJECTS`（移除投行，保留央行/政府）；「行业景气信号」放在「预期过滤」之前（避免「券商上调光模块**预期**」被误伤）。

**(8) 光通信盲区修补（用户实测驱动）**
中际旭创/新易盛/天孚/光迅午间「经营利好公告」系统没利用（舆情拉到 44 条但三层全挡：个股公告过滤 + 投行观点不算政策 + 光模块不在 DOMAIN_MAP）。修补：加「光模块→CPO(886033.TI)」+ 行业景气信号通道 + 投行词表修正。

**(9) 可下单推荐卡片化 + 盘中全景面板**
- `render()` 的「一、可下单推荐」从表格改卡片：每只候选展示「标的/题材/阶段/现价 + 买区/止损/止盈/风险 + 入选原因(`candidate_reason`) + 买入触发(`entry_trigger` 三条件)」。
- 新增 `_aux_panel()`「盘中全景」面板：外盘信号 + 盘中近似题材梯队（含中军）+ LLM 兜底 + 交叉验证分歧，插在「四、挂单池」与「五、已知局限」之间。

**(10) closing 时段空梯队边界（已知，未修）**
15:00~16:30（收盘后、官方数据未发布）跑 daily_panorama，`limit_up.engine` 会尝试生成当天空梯队（涨停 0 只）→ ladder/playbook 步骤失败 + 心跳告警。**选股不受影响**（回退上一完成交易日梯队）。待数据更新（涨停名单 17~18 点、题材指数 19~20 点，完整约 20:00）后再跑即可。若要修：引擎在「涨停 0 只」时降级（心跳记 skip，不报 fail）。

---

## 24. 代码注释与文档同步（2026-10-23）

**起因**：全库扫描一次，回答「代码注释与文档对得上现状吗」。结论是**文档层的结论仍成立，但注释层有四层是空地，另有两处现状数字已过期**。

### 24.1 扫描口径（可复现）

用 **AST** 统计（不是 grep）：模块 docstring、每个函数/类的 docstring 是否存在。排除 `data/`、`.git`、`.archive/`、`.workbuddy/`。

| 阶段 | 文件 | 行数 | 无模块 docstring | 无 docstring 的符号 |
|:--|--:|--:|--:|--:|
| 扫描前 | 205 | 58,249 | 28 | **762** |
| 同步后 | 205 | 59,134 | 21 | **571**（−191） |

分目录看（同步后）：

| 目录 | 无 docstring 符号 | 状态 |
|:--|--:|:--|
| `config/` | **0** | ✅ 全覆盖 |
| `datahub/`（含 adapters） | **0** | ✅ 全覆盖 |
| `engine/` | **0** | ✅ 全覆盖 |
| `quant/`（含 gate/limit_up/news/screen/ths_concept/backtest） | **0** | ✅ 全覆盖 |
| `scripts/` | 374 | 仅补 A 档线上活跃脚本（见 24.2） |
| `artifacts/` | 165 | 未动（本地取证区，不进版本库） |
| `tests/` | 32 | 未动（测试名即规格） |

### 24.2 本轮改了什么

**(1) 四层库全部补齐（config / datahub / engine / quant，179 个符号）**
原则：**只写「读代码看不出来的东西」**，不复述函数名。重点补的是四类：

- **契约**：返回 `None` 还是 `0`（如 `sha1_of_file` 的 `None` = 「原本没有旧内容」，与「哈希不等」完全是两件事）；
- **代价/取舍**：`_covers()` 用「首尾包住」判缓存命中，中间缺一两天也算命中（刻意的，逐日核对会让每次全量重取）；
- **陷阱**：`daily_history._read_disk()` 返回空 ≠ 没有历史；`realtime.info()` 未启用时返回的 dict **形状不同**（缺键），调用方必须 `.get()`；
- **口径**：`realtime` 四类拦截方法「先官方后合成」的退场条件、`ths_daily` 合成 bar 是**等权退化口径**而非指数编制口径。

**(2) 七个空 `__init__.py` 补包级 docstring**
`quant/` `quant/gate/` `quant/limit_up/` `quant/news/` `quant/screen/` `datahub/adapters/` `scripts/` —— 每个都写清「这层管什么、不管什么、关键约束是哪三条」，并给出子模块职责表。`quant/__init__.py` 里补上了**四层分层边界**（datahub 取数 / quant 计算 / engine 编排 / scripts 入口），这是新人最容易搞混的地方。

**(3) A 档线上活跃脚本补注释（13 个文件）**
`daily_panorama`（六步流程 + 心跳 fail-visible 语义）、`low_absorb`（线上与回测共用同一份规则）、`build_playbook`（三种本金口径不可混、`_sum_w` 为何用 `w_target_pct`）、`check_data` / `check_freshness` / `daily_guard` / `gen_scripts_index` / `settle_pick` / `settle_playbook` / `snapshot_members` / `build_live_report` / `ab_ths_index`。

### 24.3 修正的过期现状数字（文档纠错，不是功能改动）

| 位置 | 原值 | 实测值（2026-10-23） | 判据 |
|:--|:--|:--|:--|
| §4 `selftest.py` 项数 | 1016 项 | **1019 项** | 实跑 `selftest.py` 输出「合计 1019 项」 |
| §4 回测缓存体量 | 1361 MB / 329 文件 | **1653 MB / 355 文件** | 遍历 `data/backtest/cache` 求和 |

★ 其余章节里的「181 / 265 / 384 / 521 / 1016 项」属**历史记录**（各自标注了当时日期），未改 —— 历史记录写的是当时的事实，改成现值反而是伪造。

### 24.4 扫描中发现的两个真实问题（已记录，未改行为）

1. **`datahub/registry.py::probe_all(live_mcp=True)` 的参数是死的** —— 函数体从未引用它。已在 docstring 里如实标注「当前实现未使用该参数（历史遗留签名，保留以免破坏调用方）」，**不改签名**（改签名会动到调用方，属于另一件事）。
2. **MCP 适配器的 `probe()` 是「声明式」状态** —— `ok=True` / `sample_count` 来自 2026-09-30 的实测结论，不是本次调用结果（Python 侧发起不了 MCP 调用）。已在模块 docstring 顶部加警示：「`probe()` 全绿 ≠ 此刻全部可连通，真实连通性须以 `logs/mcp_queue/` 回收结果复核」。这条不写清，体检报告很容易被当成连通性证据。

### 24.5 验证（改注释也必须过闸门）

回归命令与结果：

```bash
E:/anaconda3/python.exe scripts/selftest.py                      # 1019/1019 通过
E:/anaconda3/python.exe scripts/smoke.py                         # 32/32 通过
E:/anaconda3/python.exe scripts/gen_scripts_index.py --check     # 78 个脚本 A15/B63/C0，一致
```

★ 为什么要重跑 `gen_scripts_index`：`scripts/__init__.py` 原来没有 docstring，清单表里显示「（无 docstring）」；补上之后**清单内容变了**，不重跑就会被 `daily_guard` 判据 E 报「清单陈旧」。这是「改注释也会影响派生物」的一个实例。

---

## 25. 全链路实跑验证与缺陷修复（2026-10-24 凌晨）

**触发**：执行一次完整选股并对系统做端到端验证。时间点 **2026-10-24 00:05（周六，非交易日）** —— 这个时间点本身就是一次压力测试：它是「跨日 + 非交易日 + 凌晨」三重边界。

**结论**：流程能跑完（8 步全 0、心跳健康），但**暴露了 7 个缺陷**（含 2 项初判可疑、经审计**不成立**的），全部已修或已定性；其中 1 个缺陷造成不可恢复的数据覆盖。修复后重跑：基准日正确、口径自洽、smoke 32/32、selftest 1051/1051。

### 25.1 缺陷清单

| # | 症状 | 根因 | 修法 |
|:--|:--|:--|:--|
| **D1** | 周六凌晨跑，基准日 `as_of=20261022`（周四），应为 `20261023`（周五） | `resolve_context()` 非交易日分支用 `prev_trading_day()`，而它语义是「**严格早于**今天」⇒ 在非交易日的今天上取 `[-2]`，**多退一天** | 新增 `realtime.latest_completed_trading_day()`（**含当天**），非交易日分支改用它 |
| **D2** | 报告表格 16 只、挂单池 2 只，**两个口径混用** | `daily_panorama.latest_pick_json()` 按文件名字典序取 `[-1]`：同日 `_0005` 排在 `_2053` 之前 ⇒ 读到当天更早的旧结论 | 改为**解析 `engine.pick` stderr 打印的产物路径**（唯一无歧义的「刚写的这一份」）；目录扫描只作回退 |
| **D3** | `oversold_bounce --scan` 抛 `KeyError: '20261024'` | `scan()` 用 `now()` 的今天做 `maps[date]` 的键；周末/凌晨该日不在 `maps` 里 | 实际扫描日取 `days[-1]`（≤ 目标日的最近交易日），台账 `date` 也记实际扫描日 |
| **D4** | 超跌台账**完全写不进去**（`ValueError: facts 的主键在 rows 中不存在(key=date)`） | `scan_and_write()` 仍用单字段 `key="date"`，而 10-23 只把 `settle()` 改成了复合主键 ⇒ fact 键 `"date\|ts_code"` 对不上 | `scan_and_write()` 同时改 `key=("date","ts_code")` |
| **D5** | `playbook_20261023.json` 停在 20:53，但 `playbook-20261023.html` 变成 00:11 的新数据 | `build_playbook` 在 JSON 被冻结**拒绝**后，仍用新 `out` 渲染并覆盖 HTML | 拒绝时改为**用磁盘旧 JSON 渲染**；读不回来则跳过 HTML（宁可不更新，也不许两个形态不同源） |

**D1 与 D2 是叠加关系，这一点很关键**：D1 让产物文件名变成 `pick_20261022_*`，D2 又按字典序挑中了更晚的 `pick_20261023_2053`，于是「表格读 10-23、挂单池算 10-22」同时成立，而**表面完全看不出来**（报告排版、字段、时间戳都正常）。只修其中一个，另一个仍会以别的形式复发。

### 25.2 数据完整性事件（必须如实记录）

D1 触发的第一轮运行（00:05）以 `as_of=20261022` 写盘，而 `engine.pick` 对 `theme_pick_<date>.json` 用的是 **`force=True`**（2026-10-13 取消了「已封存件不许改写」的门禁）⇒ 覆写了 **`reports/theme_pick_20261022.json`** 与 **`reports/pick-20261022.html`**。

- 这两个文件**未被 git 跟踪**（`git status` 显示 `??`），**原版本无法恢复**。
- 冻结流水有留痕（`data/freeze/conflicts.jsonl` 有 `status=forced` 与新旧 sha1），但流水只记哈希、不存内容。
- 当前 10-22 的这两个产物是「2026-10-24 00:05 用当时数据重算」的版本，**不是原版**；不要拿它当 10-22 当天交付的原始快照引用。

**代价结论**：`force=True` 换来「任何时候重跑都能更新结论」，代价是**已交付的历史派生物可被静默覆盖**。要么接受这个代价（现状），要么给 pick 的 `theme_pick` 也改成拒绝策略（但会挡住盘中正常重跑）。**这一条待决策，本文档只如实记录。**

### 25.3 修复后的实跑结果（2026-10-23 口径）

```
基准日 20261023（自动判定，周六凌晨 → 最近已完成交易日）
涨停梯队 82 只 · 题材标签 0 条（kpl_list 当次返回空）· ST 197 只
选股 engine.pick  exit=0  81s  → pick_20261023_0011.json（本次产物，stderr 解析命中）
  可下单 16 只 / 挂单池 5 只 / 题材 10 个 / 环境档位 defend
挂单计划书       exit=0   1s  → 山东矿机·北斗星通·万里扬·汉王科技·海南瑞泽
Tushare 取数     exit=0  36s  （16 只 × 27 接口）
指标计算 / 报告  exit=0   0s  → reports/panorama-20261023.html
心跳            ✓ 8 步全非 fail、无漏跑；ALERT_NEEDED=0
smoke 32/32 · selftest 1051/1051
```

**当日结论摘要**（详见 `reports/pick-latest.html` 与 `reports/panorama-20261023.html`）：

- 外盘：纳指隔夜 **-2.60%**、恒生 -3.03% ⇒ 按历史统计（46 个样本）A 股次日低开概率 91%，低吸单更易成交但情绪偏弱。
- 硬条件 4/4 全过：**广联达（002410.SZ）** —— 现价 8.66 在买区 8.48~8.70 内，止盈 10.09，失效位 60 日低点 7.88。基本面是「有利润无增长」（营收 -4.51%、净利 -11.91%），给结论必须叠加质量描述。
- 环境档位 **defend（防守）**：最多 10 笔 / 总仓位上限 50%；5 只挂单池目标权重合计 **10.03%**。
- 挂单池 5 只的止损距离 43%~65%，**远大于**可控水平 ⇒ 系统止损 `stop_atr_mult=12` 是灾难刹车口径，**不是技术止损**，实盘应以失效位为准。

### 25.4 本轮新增的三条纪律（已写入 `MEMORY.md`）

1. **「严格早于」与「含当天」是两个函数**，非交易日混用必退错一天。
2. **「本次产物」不能靠目录扫描猜**（跨午夜时文件名时分不单调），要从产出方自己打印的路径取。
3. **冻结拒绝之后，所有派生的呈现形态都必须跟随磁盘版本**，否则会出现「JSON 旧、HTML 新」的不同源。

### 25.5 定时任务与盘中路径的补充审计（同日 11:20）

**方法**：连接器全部不可用时，用**假日历 + 注入时钟**做离线断言（`artifacts/offline_verify_branches.py`，39 项全过），
不依赖网络。这条路径比"跑一次盘中"更可复现 —— 盘中只能观察到某一瞬间，注入时钟能扫全部边界。

**四分支判定（已锁进 `selftest._exec_path_checks`，28 项）**：

| 场景 | `as_of` | `overlay` | 依据 |
|:--|:--|:--|:--|
| 交易日 09:00 盘前（**定时任务**） | **T-1** | 关 | 今天还没收盘，只能用昨日收盘数据 |
| 交易日 09:20 集合竞价 | 今天 | 开 | 叠加层合成未完成 bar |
| 交易日 10:30 盘中 | 今天 | 开 | 同上 |
| 交易日 15:30 收盘后（数据未发布） | 今天 | 开 | 官方未发布 ⇒ 仍用叠加层 |
| 交易日 17:00 已收盘 | 今天 | 关 | 官方口径 |
| 周六/周日/节假日 | 最近**已完成**交易日 | 关 | 用 `latest_completed_trading_day`（含当天） |

**另外四个被检查项（D6/D9 结论：不是缺陷；D8/D11 已修）**：

- **D6「closing 时段生成空梯队污染产物」—— 不成立**：`limit_up.engine` 在「主板非 ST 涨停池为空」时
  **不落盘**并返回 3（`_validation.ok=False`），空产物不会进入跨日锁。
- **D9「盘中报告没标口径」—— 不成立**：`artifacts/panorama_report.py` 已有「⚠ 本次为盘中口径」提示条，
  逐项列出「哪些是实时合成、哪些是推算、哪些不含盘中」。
- **D8（新修）**：`oversold_bounce.scan()` 在**当日全市场日线为空**（16:35 跑、官方 17~20 点才发）时，
  原本返回 `[]` 并被打印成「今日无符合信号的标的」——把**缺数据**说成了**结论**。
  改为 `raise RuntimeError` + 退出码 4（让心跳记 fail，而不是假装跑过了）。
- **D11（2026-10-25 新修）**：`should_skip_ladder()` 原来**只看钟点**。`market_moment` 是纯钟点判据，
  周日 16:21 同样落在 `closing` ⇒ 被误判成「今日数据未发布」而**跳过重算**。
  判据补一条：只有**引擎本次的 `as_of` 就是今天**才跳过；非交易日/盘前的目标日本来就是早已收盘的
  过去某天，官方数据早发布，理应照跑重算（与「重算优先」口径一致）。
  `daily_panorama` 现在用 `resolve_context()`（与 pick **同源**）一次性拿 `moment` + `as_of`，
  不再各自算一套。

**D10：已确认为设计口径（2026-10-24 用户拍板：「就是要重算，用最新的舆情和行情」）**

盘前 09:00 跑时 `as_of = T-1`，而 `engine.pick` 对 `theme_pick` 用 `force=True`
⇒ **每个交易日盘前都会重算并覆写 T-1 的口径产物**（实测 `20261020` 被重算 5 次、
全库累计 `forced` 17 次）。

**这是要的行为，不是要修的问题。** 理由：同一交易日在 20:53 与次日凌晨两次运行，
结果**确实不同**（实测涨停 64 只 → 82 只，`limit_list_d` 夜间回填）⇒ 盘前必须用回填后的
最完整数据重算，否则拿昨天傍晚的残缺结论去挂单。

已落地的四条保障：

1. `theme_pick` 保持 `force=True`（不改成拒绝）；
2. **盘前额外合并「今天」的舆情**：`needs_today_news()` 判定为实盘盘前时，
   把 `news_<today>.jsonl` 与 `news_<as_of>.jsonl` **合并**（count/strong 相加）进题材发现 ——
   否则今早的政策消息永远用不上（自动化抓了也白抓）。
   ★ 与 `ensure_today_news()` 的「`as_of != today` 就不抓」**不矛盾**：前者管「要不要额外读今天的新文件」，
   后者管「`as_of` 那天的历史文件要不要补抓」。只有**显式传 `as_of`** 才两者都不做（保证历史可复现）。
3. 每次运行的原文**不可变留档**在 `data/live/pick_<date>_<HHMM>.json`；
4. 重算时打印 `↻` 的**说明性**日志（不是告警）。

⚠️ 但**必须与 D1 区分开**：D1 那次是 `as_of` **错退一天**（周六凌晨算成 10-22），
把 10-22 的产物当作"重算"覆盖掉，属于事故；D10 是"算的日期对、有意用最新数据覆盖"。
两者的共同前提因此是：**跨日重算前先确认 `as_of` 正确**。


### 25.6 挂单池落选原因没进交付件（D12，2026-10-25 修）

**用户疑问**：「广联达（ABCD 4/4、唯一全过）为什么不在挂单池里？」

**这不是遗漏，但报告确实没解释。** 实测数据（20261023）：

| 标的 | selector 组内位次 | ABCD 硬条件 | 止损距离 | 结局 |
|:--|--:|:--|--:|:--|
| 汉王科技 002362.SZ | **0（第 1）** | 0/4 | 55.23% | **进挂单池** |
| 久其软件 002279.SZ | 1 | 2/4 | 53.64% | 落选 |
| 广联达 002410.SZ | 2（第 3） | **4/4** | 34.92% | **落选** |

- 软件开发题材有 3 只候选，挂单池规则是 **每题材 1 只** ⇒ 取 selector 位次第 1。
- selector = **低波动 `vol20` + 贴近均线 `bias20`，纯量价、完全不含基本面**。
- **ABCD 硬条件不参与选池**，它只用于「首选」这一步的质量描述 ⇒ 于是出现
  「4/4 的票落选、0/4 的票入选」这种反直觉结果。

**缺陷在哪**：`playbook_*.json` 的 `dropped` 里写得很清楚
（「同题材已按 selector 组内位次选出 002362.SZ，本只未入选（挂单池 1 只/题材，对齐回测定稿）」），
但 `engine.pick.render()` **没有渲染这段** ⇒ `pick-latest.html`（日常主看的那份）只给结果、不给原因。

**已修**：`pick` 报告新增「同题材落选说明」表（列出被位次挤掉的票 + 原因），正文明确写出
「selector 是纯量价、不看基本面」「同题材其它票即使 ABCD 更好也不进池」「它们仍在可下单清单中」。
`playbook` 报告本来就有这张表，无需改。

**未改**：`--per-theme 1` 保持不动。它是回测定稿口径，改成 2 会让每题材多挂一只，
必须回测证明正增量后才能动（纪律：优化必须交代代价）。

**待用户决策**：若希望「ABCD 全过的票优先占坑」，那是**策略变更**（把基本面纳入选池），
不是展示修正，需要回测 —— 因为现有 selector 的 OOS 结论是建立在不含基本面的前提上的。
### 25.7 挂单池口径变更：每题材 2 只 + 组内按量能排序（2026-10-26）

**用户口径**：「挂单池每题材可取多只，但是挂单池的排序按量能和组内位置优化排序。」

| 项 | 变更前 | 变更后 |
|:--|:--|:--|
| 每题材只数 | 1（`DEFAULT_PLAN_PER_THEME`） | **2** |
| 组内排序 | `(sel_rank, ts_code)` | **`(-vol_ratio, sel_rank, ts_code)`** |
| 量能定义 | — | 当日成交额 / 前 5 日均额（低吸闸门本要求 ≥1.2x） |
| 全局截断 | `risk_pct` 升序 | **不变**（与风险预算一致） |
| `engine.pick --per-theme` | 写死 `default=1` | **`default=None` ⇒ 取常量** |

**为什么第 5 条必须改**：`pick` 与 `build_playbook` 各写一个默认值 ⇒ 把常量从 1 改成 2
**完全不生效**（实测：pick 日志仍打印「每题材 1 只」）。线上只许有**一个真源**。

**顺带修的两个 bug**：
1. **`vol_ratio` 在中间层丢失**：`_mk_item` 用 `pl.metrics`（价位指标）覆盖候选器 metrics，
   量能只剩文本「放量1.9x」。已补 `cand_metrics` + 顶层 `vol_ratio`。
   与 2026-10-21 `sel_rank` 丢失是**同一类**：字段静默丢弃、不报错、不触发闸门。
2. **`dropped ∩ rows ≠ ∅`**：一股多题材时同一票经题材 A 入选、又在题材 B 落选。
   per_theme=1 时极少撞上，改 2 后 smoke 立刻抓到。已在返回前按入选集合过滤。

**实跑（基准日 20261023）**：12 只 / 6 题材 × 2，keep_n=10、drop_n=2，目标权重 22.64%；
**广联达（量能 1.92x）进池**（此前因 `sel_rank=2` 被挤出）。
验证：`smoke` 33/33、`selftest` 1060/1060。

⚠️ **本轮未做收益回测**（只做口径/一致性验证）。历史证据是「池越大中位越向基准塌」
（池 1 +34.92% → 池 3 +29.35% → 池 5 +28.03%）⇒ 预期覆盖变宽、中位收益可能下降。
默认值需 20 seeds 回测确认；`--per-theme 1` 可随时回退。

### 25.8 多题材命中（双重认可）排序更靠前（2026-10-26）

**用户口径**：「有股票两个题材都选出了，说明双重认可，排序优先级应该更靠前。」

**查证**：20261023 的候选里只有 1 只多题材票 —— **海南瑞泽（002596）** 同时被「水利」
「旅游概念」选中（两个题材都过了可下单闸门，量能 1.43x）。而它按止损距离 65.3% **排最后**，
正是被并发上限截断丢弃的 2 只之一。用户的观察完全命中。

**改动**：

| 项 | 内容 |
|:--|:--|
| 统计 | `build_orders` 预扫描：每只票在**几个可买题材的可下单池**里（只算 `buy_allowed` ∧ `feasible` ∧ 低吸路径） |
| 字段 | rows 新增 `theme_hits`（命中数）、`themes_all`（命中题材名） |
| 排序 | `(-theme_hits, risk_pct, ts_code)` —— **多题材先占并发名额**，其后按止损距离 |
| 展示 | 题材列加 `×2 题材` 标记；正文写明「全池排序 = 多题材命中优先」 |

**效果**：海南瑞泽从「被截断丢弃」→ **第 1 位**；12 只 / keep_n=10 / drop_n=2
（被丢的变为 久其软件 53.6%、南方精工 65.3%），目标权重 22.31%。

**同步**：smoke 的排序断言改为 `(-theme_hits, risk_pct, ts_code)`。
首次用 `pill p-ok` 时 selftest 的「CSS 自闭环」立刻报未定义 —— 改回 pick CSS 已有的 `.ok`
（class 名写错 = 静默无样式，是这个项目的常见问题）。

⚠️ **仍未回测**：多题材优先 + 每题材 2 只 + 量能排序，三个改动叠加后没有收益验证。
需 20 seeds 对比三组：① 基线（per_theme=1 + sel_rank）② per_theme=2 + 量能 ③ 再加多题材优先。

### 25.9 每题材「多只」的回测对比：明确更差，默认改回 1（2026-10-26）

**同窗口**（20240102~20261023 / 678 日 / 几何 tp6·stop12·120日 / selector=`small` / seeds=1）：

| 指标 | 池 1（基线） | 池 2 | 差异 |
|:--|--:|--:|--:|
| 总收益 | **+102.26%** | +87.52% | **−14.74pp** |
| CAGR | +28.85% | +25.39% | −3.46pp |
| 最大回撤 | **23.50%** | 30.16% | **+6.66pp（更差）** |
| 交易数 | 177 | 173 | −4 |
| 胜率 | **71.2%** | 67.6% | **−3.6pp** |
| 单笔均 / 中位 | +10.215% / +16.844% | +9.703% / +16.325% | 均小幅下降 |

★ `small` / `chips` 是**确定性 selector，无抽样实现分布** ⇒ 该差异不是噪声，无需 20 seeds 即可判定。
★ 与历史口径一致：池 1 最好，池越大中位越向基准塌。

**处置**：`DEFAULT_PLAN_PER_THEME` 改回 **1**（回测最优），`--per-theme` 保留可配置。
客户口径「每题材可取多只」在**能力上已支持**，但**默认不启用** —— 因为回测是负增量。

**关键副产品**：池 1 + 量能排序的组合，让**广联达重新进池**（1.92x 是软件开发组内量能最高，
原按 `sel_rank` 只排第 3）。新挂单池 6 只 / 权重 13.81%：
海南瑞泽（×2 题材）→ 广联达 → 上海贝岭 → 弘亚数控 → 万里扬 → 南天信息。

**仍未验证**：组内量能排序、多题材优先这两项的**收益增量**。
回测侧候选只有 `{vol20, bias20}`（无个股量能），`build_plans` 逐题材独立 select（无跨题材统计），
需先复刻才能对比 —— 当前只有口径与逻辑正确性证据。

### 25.10 多题材命中是否更优：统计结论（2026-10-26）

**方法**（离线）：`pools_678_3_*.pkl`（646 信号日 × 题材 → 候选）+ `marketx_20240102_20261023.pkl`，
按「一只票当日被几个题材同时选中」分组，算 **T+1 开盘买 → 持有 N 日收盘卖** 的前向收益。
脚本 `artifacts/stat_theme_hits.py`（可复跑）。

| 命中题材数 | 样本 | 5 日均值 | 5 日中位 | 5 日胜率 | 10 日均值 | 20 日均值 |
|:--|--:|--:|--:|--:|--:|--:|
| 1 个 | 25,960 | **+0.11%** | −0.82% | 44.6% | +0.22% | +0.13% |
| **2 个** | 8,771 | **−0.05%** | **−0.98%** | 43.6% | +0.19% | +0.20% |
| ≥3 个 | 5,323 | **+0.59%** | −0.68% | 45.8% | +0.54% | +0.31% |

**显著性**：2 个 vs 1 个 → 5日 t=−1.45 / 10日 t=−0.25 / 20日 t=+0.34，**全不显著**；
≥3 个 vs 1 个 → 5日 **t=+3.48（显著）** / 10日 t=+1.79 / 20日 t=+0.73。

**结论**：
1. **「双重认可」（恰好 2 个题材）没有优势** —— 5 日均值低于单题材，中位与胜率也最差。
2. **只有 ≥3 个叠加**才有正增量，且**仅在 5 日窗口显著**（+0.48pp），10/20 日衰减。
3. **单调性不成立**：不是"越多越好"，而是 1 > 2、≥3 > 1。

**对实现的影响**：§25.8 实现的「多题材优先（≥2 生效）」**缺乏依据**，且恰好作用在"2 个"这一档。
按证据应改为 **≥3 才生效**或整体撤销 —— 已登记待决策，未擅自改动。

**口径局限**：这是候选池全体的**简单前向收益**，非实际挂单成交口径（真实下单还需回踩到买区），
也未过 `feasible` 风险预算闸门；但样本 4 万级、三窗口同向，方向可信。

### 25.11 撤销「多题材优先」+ 为什么止损距离近的排前面（2026-10-26）

**撤销**（用户决定）：`build_orders` 排序键回到 **`(risk_pct, ts_code)`**。
`theme_hits` 字段保留、报告仍打 `×N 题材` 标记（**供人判断**），但**不参与排序**。
smoke / selftest 断言同步。

#### 排序原理：止损距离升序 = **资金效率**排序，不是收益预测

**仓位公式**：`目标权重 = 单笔风险预算 ÷ 止损距离`（`RISK_PER_TRADE_PCT = 1%` 账户）。
实测逐位吻合：

| 标的 | 止损距离 | 目标权重 | 1% ÷ risk |
|:--|--:|--:|--:|
| 广联达 | 34.9% | 2.86% | 2.86% |
| 上海贝岭 | 37.0% | 2.70% | 2.70% |
| 弘亚数控 | 41.0% | 2.44% | 2.44% |
| 万里扬 | 46.5% | 2.15% | 2.15% |
| 南天信息 | 46.9% | 2.13% | 2.13% |
| 海南瑞泽 | 65.3% | 1.53% | 1.53% |

- 止损距离近 ⇒ 同样亏 1% 账户能买**更多金额** ⇒ 资金利用率高 ⇒ 排在前面。
- **不代表「越靠前越会涨」**。它实际只在**超并发上限**时决定谁先被保留
  （当日 6 只 ≤ `max_pos` 10，根本不触发截断）。
- **代价**：止损距离近通常意味着低波动/窄结构，反弹空间也小。本项目几何下 rr 固定，
  所以排序不改变盈亏比，只改变**仓位大小**。


---

## 28. 项目清理记录（2026-11-02）

> 口径：**只删「无引用 + 可重建」**；`reports/`、`data/live`、`data/levels`、`data/stages` 等
> 已交付/冻结产物**一律不动**（纪律 40）。执行清单落 `docs/cleanup-manifest-20261102.json`。

### 28.1 实际删除（1,633 个文件 / 约 1.60 GB，项目 3.8 GB → 2.1 GB）

| 组 | 内容 | 数量 | 释放 | 重建方式 |
|:--|:--|--:|--:|:--|
| A | `__pycache__/` + `*.pyc` 字节码 | 76 | 1.59 MB | 自动生成 |
| B | `artifacts/` 一次性探针脚本 | 82 | 0.38 MB | **不可重建（见 28.2）** |
| C | `artifacts/` 运行日志 / stderr 转储 | 16 | 0.40 MB | 重跑即再生 |
| D | `artifacts/` 校验截图 | 13 | 1.68 MB | 重跑即再生 |
| E | `logs/` 超 7 天运行日志 | 73 | 1.46 MB | 重跑即再生 |
| F | `data/daily/` 超 7 天未触碰的按需缓存 | 750 | 18.09 MB | 下次取数自动回填 |
| G | `data/news/backfill/` 历史回补消息 | 617 | 407.26 MB | `scripts/backfill_news.py`（**耗 Tushare 配额**） |
| H | `data/backtest/cache/` 重复窗口缓存（`prune_cache.py --keep 1 --yes`） | 6 | 1,204.10 MB | 重跑回测自动重建 |

**H 组细节**：`marketx` 4 份只差交易日 → 保留 `..._20261027`，删 `..._20261026 / _20261023 / _20261009`；
`limits` 同理保留 `..._20261027`。缓存 2,896 MB / 378 文件 → **1,692 MB / 372 文件**。
`alt_*` / `plan_*` / `portfolio_themes_*` **未动**（按参数键控、会被扫参复用，误删会让扫参白跑）。

### 28.2 ★ 事故：B 组误删 26 个带引用的取证脚本

**怎么发生的**：执行脚本按「文件名不在候选集即删」批量处理 `artifacts/*.py`（82 个），
而 `artifacts/` 混着三类东西 —— ① 一次性探针（该删）② 线上取数脚本 ③ 已交付报告/研究结论的
**唯一生成器**。②③ 被一并命中。

**影响评估（已逐项核对）**：

| 项 | 结论 |
|:--|:--|
| 线上功能 | **未受影响**。7 处代码引用的全是**注释/docstring**，无一处可执行调用；`daily_panorama` / `settle_pick` / `panorama_*` 引用的脚本均在保留名单内 |
| 已交付报告 | **未受影响**。`make_1min/30min/ledger/live_verify_report.py`、`fetch_etf/fundamentals.py`、`fetch_margin.py`、`build_fund_snap.py` 等 14 个生成器**全部保留** |
| 研究可复现性 | **受损**。26 个脚本的结论数字仍在 README §2/§26 与 `reports/`，但**复现路径消失** |
| 可恢复性 | **无**。`artifacts/` 从未入库（`git log -- artifacts/` 为空），且 `unlink` 不进回收站 |

**已补救**：
1. 18 处 README 引用 + 6 处代码注释已就地标注「脚本已于 2026-11-02 清理移除、数字保留」（见 §26.7 与
   `scripts/daily_panorama.py`、`scripts/settle_pick.py`、`scripts/pick_table.py`、
   `scripts/backtest_plan_portfolio.py`、`scripts/backtest_orderflow.py`、
   `quant/screen/selector.py`、`quant/news/overnight_global.py`）。
2. `scripts/prune_cache.py` 的 `--artifacts` 已加固：`.py` 默认**不再参与**（须显式 `--include-py`）、
   新增 `_ARTIFACT_SKIP_DIRS`（跳过线上取数区 `artifacts/panorama/`）与 `_ARTIFACT_KEEP_NAMES`（14 个生成器）。
   **加固前该规则会把 `artifacts/panorama/_market.json` 判成一次性探针删掉** —— 而它是
   `panorama_analyze.py:518` 的在线输入（下划线开头正好命中前缀规则），09:00 报告会直接坏。
3. 证据类产物（52 个 `.out`、165 个 `.json`、4 个 `.pkl` 数据集）**全部保留**，供数字追溯。

### 28.3 明确「不清理」的项及理由

| 项 | 体积 | 不删理由 |
|:--|--:|:--|
| `artifacts/panorama/` | 74 MB | **09:00 流水线的输入**（`context.json` / `_market.json` / `analysis.json`） |
| `artifacts/selector_dataset_*.pkl` | 79 MB | 3 个研究脚本的输入数据集，重算代价高 |
| `data/daily/` 近 7 天缓存 | 46 MB | 线上每日在读，冷启动会让下一次 `engine.pick` 变慢 |
| `data/backtest/cache/` 其余 372 文件 | 1.69 GB | 按参数键控、扫参复用；再删就要重跑整轮网格 |
| `.pd-team-evidence*.json` | 0.1 MB | `scripts/build_evidence.py` / `build_pd_consult_report.py` 的入参 |
| `.archive/` | 1.3 MB | 被取代但保留可追溯的历史件（纪律 40） |
| `reports/*.json` / `.fingerprint` | 13 MB | 冻结产物与口径指纹，**一律不得删** |

### 28.4 复查方式

```bash
E:/anaconda3/python.exe scripts/prune_cache.py            # 缓存体检（dry-run）
E:/anaconda3/python.exe scripts/prune_cache.py --artifacts # 取证区体检（.py 默认不动）
E:/anaconda3/python.exe scripts/gen_scripts_index.py --check
E:/anaconda3/python.exe scripts/selftest.py
```



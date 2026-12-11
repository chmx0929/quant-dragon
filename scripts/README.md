# `scripts/` 活性清单（自动生成，请勿手改）

> 由 `scripts/gen_scripts_index.py` **机械生成**（生成日 2026-12-11）。
> 手改会在下次生成时被覆盖；要改分类规则请改生成器。
> 校验一致性：`E:/anaconda3/python.exe scripts/gen_scripts_index.py --check`

**回答的问题（Round 5 P2-3）**：`scripts/` 里每个脚本「能不能删」。
本次冗余清理时靠人工 grep 引用才挡下两起误删 ⇒ 把它变成**可查询**的问题。

## 分类规则（基于证据，可解释）

引用来源四类（扫描时排除 `data/`、`reports/`、`.git`、`.archive/`、`__pycache__`）：

| 来源 | 含义 |
|:--|:--|
| `auto` | 出现在**自动化执行记录**（`.workbuddy/memory/automations/*/memory.md`）⇒ 线上在跑 |
| `live` | 被 `engine/` / `quant/` / `config/` / `datahub/` 的**代码**引用 ⇒ 在选股链路上被复用 |
| `code` | 被其他 `.py` 的**代码**引用（注释/docstring 不计，见下）⇒ 当库用 |
| `doc` | 被 `README.md` / `FINDINGS.md` 收录 ⇒ 口径或结论的产出脚本 |

★ **引用判定走 AST 代码标记，剔除注释与文档字符串**。用「整文件文本搜索」会把
「注释里随口一提」当成依赖（实测 `selftest.py` 因此被误判成被 `datahub/` 引用）。

分档（优先级自上而下，命中即止）：

| 档 | 名称 | 判据 | 含义 |
|:--|:--|:--|:--|
| **A** | 线上活跃 | 在 `DAILY_PIPELINE` 明列里 ∨ `auto` ∨ `live` | 删了**线上会坏** |
| **B** | 工具活跃 | `code` ∨ `doc` ∨ 自检覆盖 | 删了**丢可复现性** |
| **C** | 疑似孤儿 | 以上全无 | 唯一「可考虑归档」的一档 |

`DAILY_PIPELINE` 是**人为明列的每日流水线脚本**（每条在表里附**依据**）。必须明列的原因是：
**自动化提示词存在应用侧，仓库里只有执行记录**，记录未必逐个提到脚本名 ——
只靠文本命中会把真在跑的脚本漏判到 B 档（实测 `build_playbook` / `settle_playbook` /
`snapshot_members` / `check_data` 全被漏判）。

**统计**：共 **336** 个脚本 —— A 线上活跃 **26** / B 工具活跃 **161** / C 疑似孤儿 **149**。

## 已知局限（必须如实写）

- 判的是「**有没有被引用**」，不是「有没有用」。B 档里大量脚本是**实证结论的唯一产出方**
  （如 `overfit_test.py` 的 PBO/DSR、`member_audit.py` 的前视偏差量化），
  删掉就等于把结论的依据丢了。
- **C 档不等于可以删**：本清单是**必要证据**，不是充分证据。归档前仍须按纪律 25
  「删除已入库产物前必查引用」全库复查，并确认没有外部（自动化提示词之外的）使用者。
- `writes` 是从源码里**粗粒度**正则抽取的目录提示，可能漏（尤其是动态拼路径）。
- **清单不含任何时间戳**（刻意）：它是「代码结构 + 文档收录」的**纯函数** ⇒ 才能用
  `--check` 做一致性校验。**若改了任何脚本、或新增/删除脚本引用，必须重跑生成器**，
  否则自检会失败。
- **只展示「有没有引用」，不展示引用计数**（刻意）：计数会随任何文档/脚本编辑而变动，
  清单会被文档 churn 拖着抖、自检天天报不一致，最后只能被迫放宽校验。
  只报「有无」时，清单只在**引用关系出现/消失**时变化 —— 那才是有意义的信号。
- `.py` 侧只数**代码标记**（剔注释/docstring），`.md` 侧是文本命中（文档里提到即算），
  两侧口径不同 ⇒ 表中 `doc` 一列**只说明「文档提过」**，不等于被引用。
- **`doc` 只认「当前口径文档」**（`README` / `FINDINGS` / `V7_STRATEGY` / `STATUS` /
  `V7_PLAYBOOK` / `INDEX` / `交易语义`），**刻意不含 `docs/CHANGELOG.md`**：
  CHANGELOG 是全量工作流水，几乎任何跑过一两次的脚本都会被它提到 ⇒ 纳入后
  `doc` 恒真、C 档归零，「疑似孤儿」判据作废。**只收「今天仍成立」的文档，
  不收「历史发生过什么」的文档。** 要归档某个脚本前，仍应单独 grep 一遍 CHANGELOG
  确认它的历史结论有没有被别人依赖。
- `DAILY_PIPELINE` 是**人为维护**的清单：它无法自动推导（提示词在应用侧）。
  若每日流水线增删了脚本，必须同步改生成器 —— 否则 A 档会失真。
- 分类结果依赖目录结构约定（`LIVE_DIRS` / `DOC_FILES` / `AUTOMATION_DIR`），约定变了要同步改生成器。

---

## A 档 · 线上活跃（26 个）

每日流水线明列 / 执行记录提及 / 选股链路代码引用 —— **删了线上会坏**

| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |
|:--|:--|:--|:--|:--|
| `__init__.py` | scripts —— 可直接执行的入口脚本集合。 | <b>强制</b>：包标记：`import scripts.<x>` 依赖它，**不可删**<br><sub>research/attr_rank_tiebreak.py、research/rebuild/factorial_families.py</sub> | — |  |
| `backfill_limit_list.py` | 涨停池历史备份（Tushare limit_list_d 全量 → data/limit/limit_list.pkl）。 | auto、code<br><sub>e438ecfa</sub> | — |  |
| `backtest_ab_tx.py` | 可交易性约束回测：把「理论收益」压成「实盘可执行收益」。 | live、code、doc<br><sub>datahub/auto_source.py、datahub/intraday_entry.py、engine/right_side.py</sub> | data/backtest | ✓ |
| `backtest_plan_portfolio.py` | 组合层「照着下单」回测 —— 唯一一个把**真实下单规则**和**资金约束**放在一起的模拟。 | live、code、doc<br><sub>engine/pick.py、quant/flow/moneyflow.py、quant/news/llm_theme.py</sub> | data/backtest | ✓ |
| `build_playbook.py` | 交易计划书生成器 —— 把「研究结论」变成「照着下单的清单」。 | <b>强制</b>：每日流水线：每日计划书（自动化记录：交付 `reports/playbook-<date>.html`）<br><sub>engine/pick.py</sub> | data/backtest、data/limit_up、data/member_snapshots、data/news | ✓ |
| `check_data.py` | 日线缓存体检与清洗 + ★ 上游内容合理性闸门。 | <b>强制</b>：每日流水线：P1-1 已接入**每日自动化第二步**（上游内容合理性闸门）<br><sub>scripts/build_audit_report.py、scripts/build_expert_advice_r5_report.py</sub> | data/member_snapshots、data/stages | ✓ |
| `check_freshness.py` | 选股数据新鲜度检查（带重试）。供 20:00 主选股在出错时兜底。 | <b>强制</b>：每日流水线：出报告前的数据新鲜度门（纪律 13）<br><sub>scripts/build_expert_advice_r5_report.py、scripts/build_expert_advice_r6_report.py</sub> | — |  |
| `daily_guard.py` | 每日任务心跳与失败告警（P1-E，2026-10-01）。 | <b>强制</b>：每日流水线：每日心跳 + 失败告警；另有**独立看门狗**自动化<br><sub>scripts/build_expert_advice_r4_report.py、scripts/build_expert_advice_r5_report.py</sub> | data/live | ✓ |
| `daily_panorama.py` | 一键流水线：项目选股 → Tushare 个股研究 → 最终买卖结论。 | <b>强制</b>：每日流水线：**自动化唯一入口**（2026-11-05 起 08:05）：engine.pick 选股 → Tushare 27 接口取数 → 四硬条件结论 → 交付 `reports/panorama-<date>.html`<br><sub>scripts/gen_scripts_index.py、scripts/preopen_guard.py</sub> | reports/panorama-{ctx[/ | ✓ |
| `exit_v7.py` | v7 持仓卖点判定（实盘执行端）。 | auto、code、doc<br><sub>78d8066b、f04bbcbd</sub> | data/v7_membership/fine/、data/v7_membership/proxies/ | ✓ |
| `gen_scripts_index.py` | P2-3 `scripts/` 活性清单生成器（2026-10-04）。 | auto、code、doc<br><sub>f04bbcbd</sub> | — | ✓ |
| `huimaqiang_scan.py` | H01 尾盘回马枪 —— 14:50 实时扫描器 / 历史回放验证器。 | auto、live、code<br><sub>e438ecfa、config/v7.py</sub> | — |  |
| `low_absorb.py` | 板块「初期低吸」候选人 —— 买还没涨停的，而不是追已经涨停的。 | live、code、doc<br><sub>engine/theme_pick.py</sub> | data/levels | ✓ |
| `merge_news.py` | 消息面归一化 / 去重 / 追加落盘工具。 | live、code<br><sub>quant/news/pipeline.py</sub> | — |  |
| `pick_v7.py` | v7 选股核心（自上而下：大盘 → 行业/概念 → 个股）。通常由 `quant_v7.py run` 调用。 | live、code、doc<br><sub>config/v7.py</sub> | data/alt/ | ✓ |
| `pit_theme_tags.py` | 回补历史「每日活跃题材 → 成分股」PIT 面板（kpl_list.theme，按月切分）。 | live、code<br><sub>quant/theme_pit.py</sub> | — | ✓ |
| `quant_v7.py` | v7 自上而下选股 · 每日运营入口（唯一）。 | auto、live、code、doc<br><sub>78d8066b、f04bbcbd、config/v7.py</sub> | — | ✓ |
| `refresh_market_daily.py` | 增量刷新全市场日线缓存（marketx），只补最近缺失的交易日。 | auto、code、doc<br><sub>e438ecfa</sub> | — | ✓ |
| `selftest.py` | 回归自检 —— 全项目单元级 + 行为级断言，不联网。 | auto、live、code、doc<br><sub>f04bbcbd、datahub/freeze.py</sub> | data/backtest、data/levels、data/live、data/news/backfill/ | ✓ |
| `settle_playbook.py` | 实盘结算闭环（P1-D，2026-10-01）—— 把「建议」变成「可检验的记录」。 | <b>强制</b>：每日流水线：实盘结算闭环（每日推进 pending→closed）<br><sub>scripts/build_expert_advice_r5_report.py、scripts/build_sample_report.py</sub> | — | ✓ |
| `smoke.py` | 端到端冒烟测试（P1-F，2026-10-01）—— 补上「单元级自检」抓不到的跨模块缺陷。 | <b>强制</b>：每日流水线：端到端冒烟（自动化记录：`smoke 33/33`）<br><sub>scripts/build_audit_report.py、scripts/build_audit_round3_report.py</sub> | — | ✓ |
| `snapshot_members.py` | 成分股快照（P0-A 治本路径）—— 为未来的 point-in-time 回测攒历史。 | <b>强制</b>：每日流水线：每日成分快照（P0-A 前视偏差的治本路径）<br><sub>scripts/build_audit_round2_report.py、scripts/daily_panorama.py</sub> | — | ✓ |
| `v7_nav.py` | 按日 mark-to-market 计算 v7 的净值曲线与**真实净值回撤**（区别于逐笔已实现回撤）。 | live、code、doc<br><sub>engine/v7_feishu_rows.py</sub> | — | ✓ |
| `v7_shadow_account.py` | 收盘后更新两组隔离的前向模拟账户。委托只读取当时已经冻结的收盘信号。 | auto、code<br><sub>f04bbcbd</sub> | — |  |
| `v7_shadow_daily.py` | Archive the two closing signals and update their isolated forward paper accounts. | auto、code、doc<br><sub>f04bbcbd</sub> | — |  |
| `weibo_kol_snapshot.py` | 每个交易日盘前：抓取靠谱微博博主的近期推荐，写飞书「博主荐股追踪」。 | live、code<br><sub>config/v7.py</sub> | — |  |

## B 档 · 工具活跃（161 个）

被脚本互引 / 当前口径文档收录 / 自检覆盖 —— **删了丢可复现性**

| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |
|:--|:--|:--|:--|:--|
| `ab_ths_index.py` | 同花顺题材指数匹配的 A/B 验证器（2026-10-13 新增）。 | <b>强制</b>：同花顺题材指数匹配的 A/B 验证器（2026-10-13 修 P0「用海外指数判 A 股板块」时新增）。**需联网**、手动运行，不进每日流水线；但改 `quant/ths_concept/` 或 `quant/limit_up/ths_index.py` 后必须跑一次（等价于 `scripts/backtest_*.py` 那一档工具）<br><sub>scripts/audit_label_sources.py、scripts/gen_scripts_index.py</sub> | — |  |
| `alpha158.py` | Alpha158 规格因子库（156 个量价因子 + 6 个资金/筹码因子 = 162）。 | code<br><sub>scripts/deep_alpha158.py</sub> | — |  |
| `alpha_rank.py` | 次日 top1 选股 v2：Alpha101 风格特征集（~45 个）+ LightGBM **LambdaRank**。 | code<br><sub>scripts/portfolio_h.py</sub> | — |  |
| `auction_check.py` | 09:25 竞价与买入资格复核。 | code<br><sub>scripts/selftest.py、tests/test_v7_buy_eligibility.py</sub> | data/live/v7/ | ✓ |
| `audit_label_sources.py` | 股票标签来源审计 —— 系统里到底有「几套标签」，统一到同花顺意味什么。 | <b>强制</b>：★ 股票标签来源审计（2026-10-13 新增，回应「排查全部股票标签/行业/概念，统一采用同花顺题材概念标签，一股多标签」）：**只读、离线**（输入为已落盘产物，不联网、不写线上），产出 `data/backtest/label_audit.json` + `reports/label-audit-<date>.html`。盘点 5 套标签体系（kpl 题材 / Tushare 行业 / 消息词典 / 同花顺指数成分 / 新增信息层）并**现算**其冲突与多标签分布。改标签口径后应重跑<br><sub>scripts/gen_scripts_index.py、scripts/selftest.py</sub> | — | ✓ |
| `backfill_extra.py` | Tushare 高价值数据补拉（VIP 到期前，2026-12-03）。 | code<br><sub>scripts/refresh_aux_daily.py</sub> | — |  |
| `backfill_limit_z.py` | 炸板池历史备份（Tushare limit_list_d limit_type='Z' → data/limit/limit_list_z.pkl）。 | code<br><sub>scripts/sentiment_daily.py</sub> | — |  |
| `backfill_minutes.py` | A 股主板非 ST（回测股票池）历史分钟数据全量备份。 | code<br><sub>scripts/refresh_minutes_daily.py</sub> | — |  |
| `backfill_news.py` | 历史政策消息回补 —— 把 tushare `major_news` 拉成本项目 `news_<date>.jsonl` 格式。 | code、doc<br><sub>scripts/backtest_news_driven.py、scripts/build_news_backtest_report.py</sub> | data/news | ✓ |
| `backtest_ab_v2.py` | P0 全板块全时段复核（高效版）：追涨停 vs 低吸放量。 | code<br><sub>scripts/build_audit_report.py、scripts/build_intraday_report.py</sub> | data/backtest | ✓ |
| `backtest_conditions.py` | 条件回测：用户给定技术面条件，在本地日线面板上做槽位组合回测。 | code<br><sub>archive/legacy_20261206/scripts/screen_conditions.py、scripts/backtest_signal_strategy.py</sub> | — |  |
| `backtest_exec_reality.py` | 执行现实性敏感性：主路径在「更保守的成交假设」与「容量约束」下还成立吗？ | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `backtest_feasible_gate.py` | 研究：风险预算闸门（`feasible`）到底有没有意义 —— 正面对照实验。 | code、doc<br><sub>scripts/build_feasible_gate_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `backtest_news_driven.py` | 消息驱动选股 —— **跨期样本外回测**（2026-10-01 新建）。 | code、doc<br><sub>scripts/backtest_exec_reality.py、scripts/build_expert_advice_r5_report.py</sub> | data/backtest、data/news | ✓ |
| `backtest_orderflow.py` | 挂单口径回测 —— 用「你真正会下的单」重算收益。 | code、doc<br><sub>scripts/backtest_exec_reality.py、scripts/backtest_feasible_gate.py</sub> | data/backtest | ✓ |
| `backtest_portfolio.py` | 组合层回测：把「逐笔统计」升级成「资金曲线」。 | code、doc<br><sub>scripts/backtest_exec_reality.py、scripts/backtest_feasible_gate.py</sub> | data/backtest | ✓ |
| `backtest_queqiao.py` | 「鹊桥相会」战法实证检验（2026-10-12）—— 把一段经验描述变成可证伪的命题。 | code<br><sub>scripts/backtest_queqiao_intraday.py、scripts/build_queqiao_report.py</sub> | data/backtest | ✓ |
| `backtest_queqiao_intraday.py` | 鹊桥相会 · **分钟级**检验（2026-10-12）—— 只测日线测不到的三件事。 | code<br><sub>scripts/build_queqiao_intraday_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `backtest_report.py` | 生产策略完整回测报告：逐笔、资金曲线、分年/分月、回撤持续期。 | code<br><sub>archive/legacy_20261206/scripts/compare_execution_variants.py、archive/legacy_20261206/scripts/oversold_vs_current.py</sub> | — |  |
| `backtest_schemes.py` | Walk-forward (single-window) backtest for QuantBox schemes. | code<br><sub>scripts/backtest_value_hold.py、scripts/research_value_diversify.py</sub> | — |  |
| `backtest_short_horizon.py` | 离线比较 1/2/3 日低吸策略；只用训练期选持有期，留出期检验并允许空仓。 | code<br><sub>tests/test_short_horizon.py</sub> | — |  |
| `backtest_signal_strategy.py` | 信号回测：KDJ/MACD 金叉 + 三日量能形态（可按需加均线共振）。 | code<br><sub>tests/test_backtest_signal_strategy.py</sub> | — |  |
| `backtest_stage_gate.py` | 题材阶段闸门回测：有闸门 vs 无闸门（2026-11-17 用户要求）。 | code<br><sub>scripts/export_strategy.py</sub> | — |  |
| `backtest_theme_geometry.py` | 题材池**几何**敏感性扫描（离线研究，**不改线上**）。 | <b>强制</b>：题材池**几何**敏感性扫描（2026-10-13 新增）：一次建宇宙 plan、再按 `theme` 字段切片，在同一窗口上跑 `count_lo × count_hi × topN` 网格，并给出边际效应与 IS/OOS 稳健性。**只读、离线**，产物落 `data/backtest/theme_geometry_ab.json`。★ 内置**可证伪性校验**：切片结果必须与「同一子集单独建 plan」逐位一致，否则退出码 1<br><sub>scripts/build_theme_geometry_report.py、scripts/gen_scripts_index.py</sub> | — | ✓ |
| `backtest_theme_multilabel.py` | 题材**多标签** A/B 回测（2026-10-13，离线只读）。 | <b>强制</b>：★ 题材**多标签** A/B 回测（2026-10-13 新增，回应「一股可以多个题材」）：池 `S_single`（每股只贡献第 1 个题材名＝改动前）vs 池 `M_multi`（每股贡献全部题材名＝改动后），唯一变量是「第 2+ 题材是否进池」。**只读、离线**，产物落 `data/backtest/theme_multilabel_<s>_<e>.json`；含逐笔对照（键＝股票×进场日下标）与「只会出现在 M 的笔」的边际表现。★ 内置一致性断言：本地模拟与 `run_one` 笔数不等即退出码 4。改 `_ladder_themes` 或 kpl 题材分隔口径后应重跑<br><sub>scripts/build_theme_multilabel_report.py、scripts/gen_scripts_index.py</sub> | — | ✓ |
| `backtest_theme_source.py` | 题材来源 A/B 回测（离线研究，**不改线上**）。 | <b>强制</b>：题材来源 A/B 回测（2026-10-13 新增）：比较「回测现状（同花顺概念 Top-40）」/「线上式（kpl 标签映射）」/「同花顺概念全库」三套题材池的候选与收益。**只读、离线**，产物落 `data/backtest/theme_source_ab.json`；改 `scripts/backtest_ab_tx.pick_themes` 或题材口径后应重跑<br><sub>scripts/audit_label_sources.py、scripts/backtest_theme_multilabel.py</sub> | — | ✓ |
| `backtest_thursday_tp8.py` | 专项回测：每周四收盘价买入推荐股 · +8% 止盈 · 持有 5 个交易日到期卖出。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `backtest_walkforward.py` | 滚动窗口样本外检验 —— 「72 配置择优」到底有没有预测力？ | code、doc<br><sub>scripts/build_expert_advice_r6_report.py、scripts/build_portfolio_report.py</sub> | data/backtest | ✓ |
| `build_audit_round2_report.py` | 专家团审计 Round 2 交付报告（2026-10-01）。 | code<br><sub>scripts/build_expert_advice_r6_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_audit_round3_report.py` | 第三轮工程审计报告（2026-10-01）—— reports/audit-round3-<date>.html。 | code<br><sub>scripts/gen_scripts_index.py、scripts/selftest.py</sub> | — | ✓ |
| `build_buy_zone_report.py` | 买区几何寻优交付报告（2026-10-01，Round 3）。 | code、doc<br><sub>scripts/build_expert_advice_r6_report.py</sub> | data/backtest |  |
| `build_concept_map.py` | 构建「股票 ↔ 同花顺概念指数」双向映射，供题材强度/缺口检测使用。 | code<br><sub>scripts/hot_themes.py</sub> | — |  |
| `build_evidence.py` | 汇总五位成员的 evidence_handoff,生成 .pd-team-evidence.json(供 validate_evidence.py 校验)。 | code<br><sub>scripts/build_audit_report.py、scripts/build_expert_advice_r6_report.py</sub> | — |  |
| `build_expert_advice_r4_report.py` | 专家团优化建议清单（Round 4 · 2026-10-03）—— reports/expert-advice-round4-<date>.html。 | code<br><sub>scripts/selftest.py</sub> | reports/playbook_20260930.json | ✓ |
| `build_expert_advice_r5_report.py` | 专家团优化建议清单（Round 5 · 2026-10-04）—— reports/expert-advice-round5-<date>.html。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `build_expert_advice_r6_report.py` | 专家团优化建议清单（Round 6 · 2026-10-06）—— reports/expert-advice-round6-<date>.html。 | code<br><sub>scripts/selftest.py</sub> | reports/expert-advice-round5-20261004.html | ✓ |
| `build_expert_advice_r7_report.py` | Round 7 专家团优化建议报告（缺陷审计：运行时边界 / 冻结盲区 / 闸门可证伪性）。 | code<br><sub>scripts/build_portfolio_report.py、scripts/selftest.py</sub> | data/concepts/、data/intraday/、data/levels/、data/limit_up/、data/live/、data/member_snapshots/ | ✓ |
| `build_feasible_gate_report.py` | 研究报告：风险预算闸门（`feasible`）到底有没有意义。 | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_fund_panel.py` | 构建全市场财务/估值面板，供回测的「基本面门闸」使用（2026-11-03）。 | code<br><sub>scripts/backtest_plan_portfolio.py</sub> | — |  |
| `build_fund_snap.py` | 构造 PIT「硬条件」快照：{date: {code: n_pass}}，n_pass ∈ 0..3。 | code<br><sub>scripts/backtest_plan_portfolio.py</sub> | — |  |
| `build_horizon_study_report.py` | 持有期（标签期限）维度研究报告 —— 「期限甜区」到底找不找得到？ | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_intraday_report.py` | 生成第四轮交付报告：分时级买点细化 + 全样本 A/B 复核。 | code<br><sub>scripts/build_audit_round3_report.py、scripts/build_expert_advice_r6_report.py</sub> | — | ✓ |
| `build_live_report.py` | 生成「盘中实盘操作建议」HTML 报告。 | code、doc<br><sub>scripts/build_expert_advice_r6_report.py、scripts/selftest.py</sub> | — | ✓ |
| `build_main_path_report.py` | 主路径定稿报告 —— 96 组合网格寻优 + 样本外验证（2026-10-01 · 同源口径）。 | code、doc<br><sub>scripts/build_portfolio_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_news_backtest_report.py` | 消息驱动选股 —— 样本外回测报告（2026-10-01）。 | code、doc<br><sub>scripts/build_portfolio_report.py、scripts/selftest.py</sub> | — | ✓ |
| `build_portfolio_report.py` | 组合层回测报告：把「逐笔统计」变成「资金曲线」，并回答"该投多少本金"。 | code、doc<br><sub>scripts/ab_ths_index.py、scripts/audit_label_sources.py</sub> | data/backtest | ✓ |
| `build_pos_cap_report.py` | 仓位上限扫描结论报告（2026-10-02）—— reports/pos-cap-sweep-<date>.html。 | code、doc<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `build_qfq_cache.py` | 把原始日线缓存转成**前复权**（qfq）：最新交易日价格保持真实（因子=1）。 | code<br><sub>scripts/quant_v7.py、scripts/refresh_market_daily.py</sub> | — |  |
| `build_queqiao_intraday_report.py` | 研究报告：「鹊桥相会」分钟级检验（2026-10-12）。 | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_queqiao_report.py` | 研究报告：「鹊桥相会」战法到底成不成立（2026-10-12）。 | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_sample_ledger.py` | 实盘样本台账 + 偏差追踪（A-1，2026-10-11）—— 把结算事实变成**看得见**的东西。 | code、doc<br><sub>scripts/build_sample_report.py、scripts/selftest.py</sub> | data/backtest、data/live | ✓ |
| `build_sample_report.py` | 交付报告：实盘样本台账与偏差追踪（A-1，2026-10-11）。 | code、doc<br><sub>scripts/selftest.py</sub> | data/live | ✓ |
| `build_stock_taxonomy.py` | Build stock <-> industry/THS board/concept taxonomy for the detail window. | code<br><sub>scripts/export_quantbox_all.py</sub> | — |  |
| `build_tail30_cache.py` | 补齐 tail30 缓存：为所有候选 (信号日, 代码) 抓信号日分钟数据。 | code<br><sub>archive/cleanup_20261203/artifacts_tmp/_cl11.py、archive/cleanup_20261203/artifacts_tmp/_cl12.py</sub> | — |  |
| `build_theme_geometry_report.py` | 题材池几何敏感性报告 —— reports/theme-geometry-<date>.html。 | <b>强制</b>：题材池几何敏感性报告构建器（读 `data/backtest/theme_geometry_ab.json`，数字现算、不手抄）。与 `build_theme_source_report.py` 同档：**手动运行**，不进每日流水线<br><sub>scripts/gen_scripts_index.py</sub> | — |  |
| `build_theme_multilabel_report.py` | 题材**多标签** A/B 报告 —— reports/theme-multilabel-<date>.html。 | <b>强制</b>：题材多标签 A/B 报告构建器（读 `data/backtest/theme_multilabel_<s>_<e>.json`，数字现算、不手抄）。与 `build_theme_geometry_report.py` 同档：**手动运行**，不进每日流水线。★ 必须交代「代价（回撤变差）+ 差值未越 1 个标准误 + 两池非独立样本」（纪律 18；selftest 有对应断言）<br><sub>scripts/gen_scripts_index.py</sub> | — |  |
| `build_theme_source_report.py` | 题材来源 A/B 报告 —— reports/theme-source-<date>.html。 | <b>强制</b>：题材来源 A/B 报告构建器（读 `data/backtest/theme_source_ab.json`，数字现算、不手抄）。与 `build_audit_round3_report.py` 同档：**手动运行**，不进每日流水线<br><sub>scripts/gen_scripts_index.py</sub> | — |  |
| `check_pit_archive.py` | 检查某交易日PIT归档是否齐全，供以后验证。 | doc<br><sub>—</sub> | data/member_snapshots/v7/、data/v7_membership/fine/、data/v7_membership/proxies/ |  |
| `check_sell_v7.py` | v7 卖点检查（**盘中实时巡检入口**）：对模拟盘持仓逐一判定是否触发卖点。 | code、doc<br><sub>archive/cleanup_20261203/artifacts_tmp/_docs_fix.py、archive/cleanup_20261203/artifacts_tmp/_ops.py</sub> | — | ✓ |
| `compare_v7_sectors.py` | Build a dated sector research snapshot and run matched v7 classification comparisons. | code<br><sub>research/rebuild/v7_sector_panel.py、scripts/v7_etf_adjustment.py</sub> | data/backtest/cache/v7_sector_snapshots/、reports/v7_sector_comparison/、reports/v7_sector_comparison/latest/ |  |
| `concept_watch.py` | 细粒度概念监控（仅展示，不参与选股）。 | code<br><sub>archive/legacy_20261206/scripts/feishu_intraday_sync.py、scripts/sector_hourly.py</sub> | — |  |
| `current_strategy_health.py` | 当前策略健康读数：Ridge base13 Top1 / 3 日 / 3 仓，对比上证与宽基。 | code<br><sub>scripts/export_quantbox_health.py、tests/test_current_health.py</sub> | — |  |
| `deepseek_ocr.py` | DeepSeek OCR API 封装（图片 bytes -> 文本）。 | code<br><sub>scripts/weibo_overnight_collect.py</sub> | — |  |
| `dynamic_position.py` | 组合层动态仓位回测（P2-6）—— 把「固定仓位上限」改为「随市场状态动态调整」。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `excess_model.py` | 每日 1 只 · T+3 相对上证超额：规则 c_all3 vs Ridge vs LightGBM，滚动样本外。 | code<br><sub>archive/legacy_20261206/scripts/compare_execution_variants.py、archive/legacy_20261206/scripts/oversold_vs_current.py</sub> | data/backtest/cache/ | ✓ |
| `export_backtest_detail.py` | 从正式基准及其行情快照生成逐笔成交和卖后价格诊断。 | code<br><sub>tests/test_v7_exit_execution.py</sub> | — |  |
| `export_panel_v7.py` | v7 版插件面板数据导出（替代旧引擎的 export_quantbox_*）。 | code<br><sub>scripts/quantbox_refresh.py、tests/test_quantbox_refresh.py</sub> | — |  |
| `export_quantbox_all.py` | Refresh every QuantBox snapshot (rank/concepts/indices/schemes/health). | code<br><sub>scripts/export_quantbox_preopen.py、scripts/quantbox_refresh.py</sub> | — |  |
| `export_quantbox_concepts.py` | Build the THS concept-board supplement for QuantBox's 板块榜. | code<br><sub>scripts/build_stock_taxonomy.py、scripts/export_quantbox_all.py</sub> | — |  |
| `export_quantbox_first_limit.py` | First version: probability that a currently non-limit-up stock hits its | code<br><sub>scripts/export_quantbox_preopen.py、scripts/quantbox_refresh.py</sub> | — |  |
| `export_quantbox_health.py` | Write a machine-readable freshness manifest for the QuantBox plugin. | code<br><sub>scripts/export_quantbox_all.py、scripts/export_quantbox_preopen.py</sub> | — |  |
| `export_quantbox_indices.py` | Snapshot the four headline indices from Tushare for QuantBox's offline fallback. | code<br><sub>scripts/export_quantbox_all.py</sub> | — |  |
| `export_quantbox_portfolio.py` | Combine the five QuantBox schemes into a 3-slot daily portfolio. | code<br><sub>scripts/export_quantbox_all.py</sub> | — |  |
| `export_quantbox_rank.py` | Build a local EOD rank snapshot for the QuantBox 行情 tab. | code<br><sub>scripts/export_quantbox_all.py</sub> | — |  |
| `export_quantbox_regime.py` | Research candidate: MA60-oversold Top1 only when breadth/mkt5 regime passes. | code<br><sub>scripts/export_quantbox_all.py</sub> | — |  |
| `export_quantbox_schemes.py` | Build the eight QuantBox 选股方案 on the latest completed trading day. | code<br><sub>scripts/export_quantbox_all.py、scripts/export_quantbox_regime.py</sub> | — |  |
| `export_strategy.py` | 导出「当前选股系统策略」快照，供 DSH 插件「策略」Tab 展示。 | code<br><sub>tests/test_export_strategy.py</sub> | — |  |
| `factor_ablation.py` | 因子分组消融：13 维基础上逐组加入，找出「降回撤」与「拖累收益」的来源。 | code<br><sub>archive/legacy_20261206/scripts/compare_execution_variants.py、archive/legacy_20261206/scripts/oversold_vs_current.py</sub> | — |  |
| `factor_ic.py` | 因子体检：IC / ICIR / Newey-West t / 分位价差 / 覆盖度 / 分折稳定性。 | code<br><sub>scripts/org_status.py</sub> | — |  |
| `feishu_funnel_sync.py` | 把选股漏斗写入飞书「选股漏斗」页签（最新基准日在上）。 | code<br><sub>archive/legacy_20261206/research_rebuild/_patch_fsync.py</sub> | — |  |
| `feishu_merged.py` | 飞书表格通用读写 helper（页签/单元格 API）。 | code<br><sub>archive/legacy_20261206/scripts/feishu_sheet_compact.py、scripts/feishu_runlog_sync.py</sub> | — |  |
| `feishu_nav_sync.py` | 把「实盘已实现 + 回测基准净值」写到飞书「持仓监控」页签末尾（每日闭环）。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `feishu_position_sync.py` | 同步 v7 持仓到飞书「持仓监控」页签：现价、涨跌幅、持有天数、还需持有、预计卖出日、卖点状态。 | code<br><sub>archive/cleanup_20261203/artifacts_tmp/_docs_fix.py、archive/cleanup_20261203/artifacts_tmp/_sh.py</sub> | — | ✓ |
| `feishu_runlog_sync.py` | 把定时任务运行结果写入飞书「运行日志」页签（最新在上，仅保留最近 7 天）。 | code<br><sub>scripts/sector_hourly.py</sub> | — |  |
| `feishu_track_sheet.py` | 推荐追踪表 v2：按「盘前/盘中」区分买入价语义，写本地 XLSX + 飞书表格。 | code<br><sub>archive/cleanup_20261203/artifacts_tmp/_chk3.py、archive/cleanup_20261203/artifacts_tmp/_clean.py</sub> | — |  |
| `feishu_v7_record.py` | 把 v7 策略口径与每日信号写入飞书表格页签（策略说明 / 每日信号）。幂等。 | code<br><sub>archive/cleanup_20261203/artifacts_tmp/_bp2.py、archive/cleanup_20261203/artifacts_tmp/_docs3.py</sub> | — |  |
| `fetch_alt_basic.py` | 拉取 daily_basic 逐日全市场：{date: {code: {total_mv, circ_mv, turnover, vol_ratio, pe, pb}}}。 | code<br><sub>dsh-plugin-v2/lib/lab/pick_lab.py、scripts/pick_v7.py</sub> | — |  |
| `fetch_alt_daily.py` | 拉取逐日全市场 alt 面板：筹码(cyq_perf) / 两融(margin_detail)。 | code<br><sub>scripts/refresh_aux_daily.py</sub> | — |  |
| `fetch_alt_flow.py` | 拉取非量价数据：个股资金流(moneyflow) / 龙虎榜(top_list) / 大宗交易(block_trade)。 | code<br><sub>scripts/daily_panorama.py、scripts/excess_model.py</sub> | — |  |
| `fetch_alt_lhb.py` | 拉取龙虎榜（top_list）逐日全市场：{date: {code: {...}}}。 | code<br><sub>scripts/refresh_aux_daily.py</sub> | — |  |
| `fetch_anns.py` | 拉取公告（anns_d）逐日全市场：{date: {code: [title,...]}}，增量、单日不足跳过。 | code<br><sub>scripts/refresh_aux_daily.py、scripts/selftest.py</sub> | — | ✓ |
| `fetch_auction.py` | 拉取开盘集合竞价数据（Tushare stk_auction_o），覆盖回测区间。 | code<br><sub>scripts/refresh_aux_daily.py</sub> | — |  |
| `fetch_fina_ext.py` | 拉取财务质量与业绩预告因子（按公告日 PIT），供 PIT 池模型使用。 | code<br><sub>research/institutional/institutional_model.py</sub> | — |  |
| `fetch_guojin_sector.py` | 国金板块取数 CLI —— 把「板块诊断/核心个股/异动/排行」这条路走成可复现的三步。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `fetch_holders.py` | 拉取股东户数 stk_holdernumber 与限售解禁 share_float（逐日）。 | code<br><sub>scripts/refresh_aux_daily.py、scripts/selftest.py</sub> | — | ✓ |
| `fetch_industry_etf.py` | 刷新冻结的行业 ETF 映射及其基金前复权日线。 | code<br><sub>scripts/compare_v7_sectors.py、scripts/quant_v7.py</sub> | — |  |
| `fetch_lhb_inst.py` | 拉取龙虎榜席位明细 top_inst 与业绩快报 express（逐日）。 | code<br><sub>scripts/refresh_aux_daily.py、scripts/selftest.py</sub> | — | ✓ |
| `fetch_limits.py` | 拉取涨停板数据（limit_list_d）逐日：{date: {code: {limit_times, fd_amount, first_time, last_time, open_times, up_stat}}}。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `fetch_margin.py` | 拉取融资融券明细（按日批量），供「去杠杆/爆仓风险」因子验证。 | code<br><sub>scripts/backtest_plan_portfolio.py</sub> | — |  |
| `fetch_mins_agg.py` | 分钟级聚合拉取：每只股票每天算「开盘到 10:00 / 10:30 的量价特征」，压缩存储。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `fetch_sse_daily.py` | 上证指数日线本地快照（`data/index/sse_daily.pkl`）的抓取与增量更新。 | code<br><sub>research/rebuild/topdown_v9.py、scripts/quant_v7.py</sub> | — | ✓ |
| `fetch_stk_factor.py` | 拉取 Tushare `stk_factor_pro` 技术因子（按日全市场，只保留候选股）。 | code<br><sub>research/institutional/institutional_model.py、scripts/update_stk_factor.py</sub> | — |  |
| `fetch_tail30.py` | 单点抓取信号日尾盘 30 分钟涨跌（供 pick_v7 实时补齐缓存）。 | code<br><sub>archive/cleanup_20261203/artifacts_tmp/_cl13.py、dsh-plugin-v2/lib/lab/pick_lab.py</sub> | — |  |
| `fetch_ths_concepts.py` | 拉取同花顺概念指数日线（用于概念层板块判断）。 | code<br><sub>scripts/quant_v7.py</sub> | — |  |
| `fetch_ts_factors.py` | 拉取 Tushare 因子库的月度截面（factor_value），供模型对比与组合回测。 | code<br><sub>tests/test_fetch_audit.py、tests/test_fetch_partial_guard.py</sub> | — |  |
| `funnel_v7.py` | v7 选股漏斗（**直接复用 pick_v7 的内置打点**，保证与生产完全一致）。 | code<br><sub>archive/legacy_20261206/research_rebuild/_f3.py、archive/legacy_20261206/research_rebuild/_patch_funnel.py</sub> | — |  |
| `gen_strategy_tables.py` | 生成「各层买卖点」表格（README / V7_STRATEGY 共用），并校验与 config 一致。 | code、doc<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `harvest_ths_labels.py` | 拉取同花顺全量标签成分（1579 个有区分度的指数），供回测 universe 使用。 | code<br><sub>scripts/backtest_portfolio.py</sub> | — |  |
| `hot_picks.py` | 补充观察池：从「未进题材池的强势概念」里筛出**符合低吸条件**的票。 | code<br><sub>scripts/daily_panorama.py</sub> | — |  |
| `hot_themes.py` | 概念指数强度扫描 —— 补上「题材池漏掉普涨型赛道」的盲区。 | code<br><sub>archive/legacy_20261206/research_rebuild/zhongjun_rules.py、scripts/daily_panorama.py</sub> | — |  |
| `intraday_scan_backtest.py` | 盘中扫描卖出 overlay（v2）：大盘 R1 + 个股 R2/R3 盘中判定；板块 R4~R6 仍收盘判定。 | code<br><sub>archive/legacy_20261206/scripts/intraday_10min_test.py、scripts/intraday_10min_fixed.py</sub> | data/backtest/cache/、data/minute/by_stock/ | ✓ |
| `intraday_sell_1445.py` | 14:45 盘中卖点扫描（个股/板块规则），作为收盘确认之前的预警。 | code<br><sub>archive/legacy_20261206/scripts/feishu_sell_sync.py、tests/test_v7_exit_execution.py</sub> | — |  |
| `live_today.py` | 盘中实盘操作建议：用实时快照评估「昨天选出的候选池」今天该怎么做。 | code、doc<br><sub>scripts/build_audit_report.py、scripts/build_expert_advice_r5_report.py</sub> | data/live | ✓ |
| `market_volume.py` | 全市场成交量预估：实时累计成交额 → 折算全天 → 与近 20 日均量比较。 | code<br><sub>archive/legacy_20261206/scripts/feishu_intraday_sync.py</sub> | — |  |
| `measure_label_horizon_snr.py` | 标签期限信噪比剖面（只读研究工具，不参与选股链路）。 | code<br><sub>scripts/build_horizon_study_report.py、scripts/selftest.py</sub> | — | ✓ |
| `member_audit.py` | 成分股口径审计（P0-A / P0-B，2026-10-01）—— 把「前视偏差」从标注变成量级。 | code、doc<br><sub>scripts/gen_scripts_index.py、scripts/overfit_test.py</sub> | — | ✓ |
| `model_zoo.py` | 机构式多模型集成：GBDT 家族 + 线性 + Bagging，横截面 rank 平均。 | code<br><sub>scripts/ensemble_stability.py</sub> | — |  |
| `news_discovery_metrics.py` | P2-2 消息驱动的**题材发现**指标（信息类，**不参与选股排序**）。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news | ✓ |
| `nowcast_intraday.py` | 盘中梯队预览（nowcast）—— 用实时行情推算「此刻」的涨停板与连板高度（2026-10-13 新增）。 | code、doc<br><sub>scripts/selftest.py</sub> | data/live | ✓ |
| `optimize_buy_zone.py` | 买区几何寻优（2026-10-01）。 | code、doc<br><sub>scripts/backtest_plan_portfolio.py、scripts/build_buy_zone_report.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `optimize_main_path.py` | 主路径网格寻优 —— 在「收益率优先、胜率做门槛」口径下找出最优方案。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `overfit_test.py` | 过拟合检验（P0-C，2026-10-01）—— 回答「96 组网格选出的冠军是不是运气」。 | code、doc<br><sub>scripts/gen_scripts_index.py、scripts/selftest.py</sub> | — | ✓ |
| `oversold_bounce.py` | 超跌反弹信号（独立策略，T+1 卖出）—— 与「题材低吸」完全分离。 | code<br><sub>scripts/daily_panorama.py、scripts/selftest.py</sub> | — | ✓ |
| `parse_strategy_nl.py` | 自然语言策略 → 可执行条件 JSON（调用 DeepSeek/OpenAI 兼容接口）。 | code<br><sub>tests/test_strategy_nl.py</sub> | — |  |
| `pick_table.py` | 个股推荐总表（唯一展示口径）——把「舆情推导 + 梯队信息 + 四条硬条件」压进同一张 Markdown 表。 | code<br><sub>scripts/daily_panorama.py、scripts/selftest.py</sub> | data/live/ | ✓ |
| `pit_members.py` | 可回补的 PIT 行业成分（申万 index_member 的 in_date / out_date）。 | code<br><sub>scripts/compare_v7_sectors.py、scripts/pit_lookahead.py</sub> | — | ✓ |
| `portfolio_opt.py` | 组合层优化实验：每日 N 只等权 + 指数高波动闸门。 | code<br><sub>archive/legacy_20261206/scripts/compare_execution_variants.py、archive/legacy_20261206/scripts/oversold_vs_current.py</sub> | — |  |
| `prune_cache.py` | 回测缓存体检 / 清理 —— `data/backtest/cache/` 的体积治理入口。 | code、doc<br><sub>scripts/build_audit_round3_report.py、scripts/build_expert_advice_r6_report.py</sub> | — | ✓ |
| `quantbox_refresh.py` | Refresh the current QuantBox panel using the exporter for its snapshot engine. | code<br><sub>dsh-plugin-v2/lib/lab/pick_lab.py、scripts/pick_v7.py</sub> | — |  |
| `rebuild_tail30_cache.py` | 用本地分钟 parquet 重建 tail30 缓存（不再依赖 Tushare 抓取）。 | code<br><sub>dsh-plugin-v2/lib/lab/pick_lab.py、scripts/pick_v7.py</sub> | — |  |
| `refresh_aux_daily.py` | 20:00 主任务内的辅助/研究数据增量刷新（不单独建每日任务）。 | doc<br><sub>—</sub> | — |  |
| `refresh_minutes_daily.py` | 20:00 主任务内的全市场分钟增量刷新（不单独建每日任务）。 | doc<br><sub>—</sub> | — |  |
| `research_factor_library.py` | Cross-sectional factor library: fixed signs from 2022-2023, OOS 2024-2026. | code<br><sub>archive/legacy_20261206/scripts/research_candidate_attribution.py、scripts/research_fixed_composite.py</sub> | — |  |
| `research_regime_overlay.py` | Regime overlay on the strongest factor from the library (dist60) + composite. | code<br><sub>archive/legacy_20261206/scripts/research_candidate_attribution.py、scripts/research_regime_exit.py</sub> | — |  |
| `research_regime_variants.py` | Variant grid for the positive regime-dist60 candidate. | code<br><sub>archive/legacy_20261206/scripts/research_candidate_attribution.py、scripts/research_fixed_composite.py</sub> | — |  |
| `research_value_filters.py` | 价值族过滤条件试验：低波 / 中盘 / 大盘趋势闸门，各配 20 日持有（2026-11-16）。 | code<br><sub>scripts/research_value_diversify.py、scripts/research_value_gate_robust.py</sub> | — |  |
| `research_walkforward_v2.py` | Walk-forward v2: longer OOS (2024-2026), 2026 holdout, turnover/cost scenarios. | code<br><sub>scripts/research_fillable_rank.py、scripts/research_open_auction.py</sub> | — |  |
| `screen_v7.py` | 本地 v7 选股（供 DSH 「量化看盘」插件调用）。 | code<br><sub>tests/test_v7_screen_profile.py</sub> | — |  |
| `sector_hourly.py` | 盘中每小时（10:30/11:30/13:30/14:30）：扫描 50 个行业 ETF 的实时强弱。 | code、doc<br><sub>archive/cleanup_20261203/artifacts_tmp/_cl4.py、archive/cleanup_20261203/artifacts_tmp/_cl5.py</sub> | — | ✓ |
| `sentiment_daily.py` | 每日市场情绪温度分（PIT，无前视）。生产与回测**同一份口径/同一份数据**。 | doc<br><sub>—</sub> | — |  |
| `sentiment_intraday.py` | 盘中实时情绪温度分（用腾讯快照算，供 30 分钟扫描 / 盘中卖点使用）。 | code<br><sub>archive/legacy_20261206/scripts/feishu_intraday_sync.py、dsh-plugin-v2/lib/lab/pick_lab.py</sub> | — |  |
| `settle_pick.py` | 把 `engine.pick` 的推荐结算进**独立台账**（与 playbook 台账分开）。 | code<br><sub>scripts/daily_panorama.py</sub> | — |  |
| `short_optimize.py` | 短打优化实验：题材强度/新鲜度/个股短线形态 + 出场规则（开盘价买入）。 | code<br><sub>research/institutional/institutional_model.py、scripts/excess_model.py</sub> | — |  |
| `smoke_v7.py` | v7 生产链的**端到端冒烟**（离线，只读磁盘产物 + 纯函数）。 | doc<br><sub>—</sub> | — |  |
| `snapshot_block_features.py` | 板块特征面板 —— 把已落盘的国金板块诊断整理成「每板块一行」的数据表。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `snapshot_pick.py` | 盘中快照选股（端到端验证）：用实时行情合成"今天已收盘"的一根日线，跑正版 pick_v7。 | code<br><sub>archive/cleanup_20261203/artifacts_tmp/_cl4.py、archive/cleanup_20261203/artifacts_tmp/_sh.py</sub> | — |  |
| `stop_stress.py` | 止损压力测试 —— 算持有期内「最大不利偏移」(MAE) 分布，判断 6×ATR 止损是否形同虚设。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `strategy_health.py` | 策略失效监控（P1-1，README 长期遗留项）。 | code<br><sub>scripts/backtest_plan_portfolio.py、scripts/build_expert_advice_r4_report.py</sub> | — | ✓ |
| `study_v7_rank_pairs.py` | 同一信号日、同一行业内配对比较合格候选；未来收益只用于事后评价。 | code<br><sub>tests/test_v7_buy_eligibility.py</sub> | — |  |
| `tail30_sweep.py` | 尾盘 30 分钟过滤阈值全区间扫描（0.3 ~ 3.0，含「关闭」对照）。 | code<br><sub>scripts/tail30_sweep_report.py</sub> | — |  |
| `update_ths_index.py` | 把 THS 指数日线（idx_daily / strong_index）增量更新到最新交易日。 | code<br><sub>scripts/refresh_aux_daily.py</sub> | — |  |
| `v7_annual_benchmark.py` | 按策略净值的交易区间计算上证价格指数收益、策略净收益与算术超额。 | code<br><sub>scripts/v7_review.py、tests/test_v7_annual_benchmark.py</sub> | — |  |
| `v7_fill.py` | v7 实盘成交台账（append-only JSONL）。**记录真实成交，不参与任何策略计算。** | code<br><sub>scripts/feishu_nav_sync.py、scripts/quant_v7.py</sub> | — |  |
| `v7_pit_history.py` | Backfill dated fine industries or capture today's production classifications. | code<br><sub>research/rebuild/v7_pit_comparison.py</sub> | — |  |
| `v7_reconcile.py` | v7 持仓台账对账：**从成交流水推导持仓**，再与 `v7_positions.json` 比对。 | code、doc<br><sub>scripts/quant_v7.py、scripts/selftest.py</sub> | — | ✓ |
| `v7_review.py` | 按生产参数回放 v7 交易并汇总最近五个信号日的纸面台账。 | code、doc<br><sub>archive/cleanup_20261203/artifacts_tmp/_cl14.py、archive/cleanup_20261203/artifacts_tmp/_cl7.py</sub> | — | ✓ |
| `v7_survival_panel.py` | 信号级存活面板：把「活过 D2」当成买点的即时评分，不必等卖出。 | code、doc<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `validate_main_path_oos.py` | 主路径样本外验证 —— 96 组合网格第一名，是真的稳，还是过拟合？ | code、doc<br><sub>scripts/selftest.py、tests/test_short_horizon.py</sub> | data/backtest | ✓ |
| `weekly_review.py` | 每周复盘：把“感觉”换成可核对的近 20 笔成绩单。 | code<br><sub>scripts/v7_review.py、tests/test_weekly_review.py</sub> | — |  |
| `weibo_overnight_summary.py` | 次日08:00 汇总：上一交易日15:00至当日08:00发布的微博（按帖子created_at过滤，不按抓取时间）。 | code<br><sub>scripts/feishu_overnight_brief_sync.py、scripts/weibo_reco_filter.py</sub> | — |  |
| `zone_parity.py` | 买区参数化**等价性**校验（2026-10-01）。 | code、doc<br><sub>scripts/build_buy_zone_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |

## C 档 · 疑似孤儿（149 个）

全库无引用 —— **唯一「可考虑归档」的一档**，归档前仍须查引用

| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |
|:--|:--|:--|:--|:--|
| `abort_gap_test.py` | G1：abort-open-gap 参数化验收 + 邻域 A/B。 | —<br><sub>—</sub> | — |  |
| `adjust_duration_study.py` | 调整时长 vs 后续上涨幅度：全市场事件研究（2022-2026，qfq 本地缓存）。 | —<br><sub>—</sub> | — |  |
| `analyze_capacity.py` | 容量-成本曲线：这套策略在多大资金下还能成立？ | —<br><sub>—</sub> | — |  |
| `auction_filter_test.py` | 对回测结果施加"竞价确认"过滤，比较扣掉强竞价笔数后的累计收益。 | —<br><sub>—</sub> | data/backtest/cache/ |  |
| `audit_fundamental_filter.py` | 四条件对回测交易的**事后归因**（2026-11-03，含 PE 三年分位）。 | —<br><sub>—</sub> | — |  |
| `audit_quantbox_forward.py` | Post-close audit of archived pre-open recommendations. | —<br><sub>—</sub> | — |  |
| `audit_stk_factor_nan.py` | Audit stk_factor_pro panel NaNs: pre-list vs suspension vs actionable gaps. | —<br><sub>—</sub> | — |  |
| `auto_optimize.py` | 自迭代策略优化器 —— 自动跑批量配置、多窗口评估、台账记录、排行榜。 | —<br><sub>—</sub> | — |  |
| `backfill_adj_factor.py` | 复权因子全量备份（Tushare adj_factor，按日拉全市场）。 | —<br><sub>—</sub> | — |  |
| `backfill_limit_detail.py` | 补全涨停明细历史（20240102 起）：`limit_list_d` 全字段逐日落地。 | —<br><sub>—</sub> | — |  |
| `backfill_minutes_bj.py` | 补拉北交所 920/8x/4x 段分钟数据（此前误判「Tushare 不提供」，实测有）。 | —<br><sub>—</sub> | — |  |
| `backtest_tops.py` | 首选池 / 非首选 / 挂单池∩首选 的对照回测。 | —<br><sub>—</sub> | — |  |
| `backtest_value_hold.py` | 价值族持有期扫描：3 / 10 / 20 / 60 个交易日（2026-11-16）。 | —<br><sub>—</sub> | — |  |
| `bbd_vs_sentiment.py` | 修正 AUC 后重算 BBD vs 情绪分；并比较组合。 | —<br><sub>—</sub> | data/alt/ |  |
| `bili_video_analyze.py` | B站视频分析：音频ASR + 关键帧OCR + 股票/策略抽取。 | —<br><sub>—</sub> | — |  |
| `breakout_ma_sweep.py` | 突破均线窗口 MA3~MA10 + 量能阈值对照（现行 107 笔基准）。 | —<br><sub>—</sub> | — |  |
| `build_audit_report.py` | 生成「项目扫描 + 专家团会诊」HTML 报告。 | —<br><sub>—</sub> | — |  |
| `build_intraday_features.py` | 从 1 分钟线提取「每日日内特征」表（边拉边降维，不保留原始分钟数据）。 | —<br><sub>—</sub> | — |  |
| `build_market_themes.py` | 构建「全市场 股票→同花顺概念」映射（2026-11-16）。 | —<br><sub>—</sub> | — |  |
| `build_moneyflow_panel.py` | 构建主力资金流面板（Tushare `moneyflow` 按日批量）。 | —<br><sub>—</sub> | — |  |
| `build_p1_report.py` | P1 验证报告：线上 `low_absorb` 完整规则回测。 | —<br><sub>—</sub> | data/backtest |  |
| `build_pd_consult_report.py` | 按「会诊过程与最终输出协议」生成专家团会诊结论报告（HTML）。 | —<br><sub>—</sub> | — |  |
| `build_pd_evidence.py` | 把 PD 专家团各成员的交接 JSON 合并为事实闸门可校验的证据包。 | —<br><sub>—</sub> | — |  |
| `build_theme_hhi.py` | 生成「题材 → 成分股行业集中度(HHI)」缓存，供排除闸门使用。 | —<br><sub>—</sub> | — |  |
| `build_ths_pool.py` | 把 THS 全量数据整理成回测可用的概念池（N 概念 + TH 主题 + S 特色）。 | —<br><sub>—</sub> | — |  |
| `build_walkforward_report.py` | 滚动窗口样本外检验报告。 | —<br><sub>—</sub> | data/backtest |  |
| `capacity_study.py` | 容量与成本敏感性：这套策略能装多少钱、滑点翻倍后还剩多少。 | —<br><sub>—</sub> | — |  |
| `chase_filter_test.py` | “不追高”过滤器回测：在同一 Ridge 选股上，加入候选层硬过滤后效果如何。 | —<br><sub>—</sub> | — |  |
| `concept_ladder.py` | 概念板块涨停梯队：龙头 / 中军 / 连板结构。 | —<br><sub>—</sub> | — |  |
| `deep_alpha.py` | AlphaNet 风格序列深度模型 —— 替代 LightGBM 的对照实验。 | —<br><sub>—</sub> | — |  |
| `deep_alpha158.py` | AlphaNet 式残差 MLP 模型（162 因子输入）—— 深挖版。 | —<br><sub>—</sub> | — |  |
| `dl_nextday.py` | 次日选股模型（滚动训练 + 每日 top1 + 次日回填）—— 支撑「每 24 小时一版最优」。 | —<br><sub>—</sub> | — |  |
| `ensemble_stability.py` | Ridge+HGB 双模型集成的种子稳健性检验。 | —<br><sub>—</sub> | — |  |
| `etf_premium_corr.py` | 纳指 ETF 溢价率与相关性检验。 | —<br><sub>—</sub> | — |  |
| `export_quantbox_preopen.py` | Pre-open refresh for QuantBox: run at ~21:00 on a trading day. | —<br><sub>—</sub> | — |  |
| `extend_history.py` | 扩独立样本：并行重建更长的全市场行情与涨停缓存。 | —<br><sub>—</sub> | — |  |
| `factor_incremental.py` | 晋级前的组合层增量检验：base(13) vs base+新因子，同一套三折/撮合/持仓规则。 | —<br><sub>—</sub> | — |  |
| `factor_pair_scan.py` | 双因子交互扫描：在**可成交域内**检验「融资余额 × 筹码」等组合是否有条件效应。 | —<br><sub>—</sub> | — |  |
| `fast_sweep.py` | 高速批量回测（一次加载 + 一次建计划，批量评估）—— 用于大规模参数扫描。 | —<br><sub>—</sub> | — |  |
| `feishu_blogger_ledger_sync.py` | 飞书「博主推荐台账/博主胜率」：记录买卖方向，后续回测。 | —<br><sub>—</sub> | — |  |
| `feishu_hmq_sync.py` | 把 H01 尾盘回马枪最新扫描结果写入飞书「回马枪信号」页签（只读信号，不下单）。 | —<br><sub>—</sub> | — |  |
| `feishu_leader_board_sync.py` | 飞书「龙头追踪」：以当前位置为主，记录历史板块/龙头案例，并每日更新历史分位。 | —<br><sub>—</sub> | — |  |
| `feishu_overnight_brief_sync.py` | 把08:00微博隔夜早报写入飞书「博主荐股追踪」。 | —<br><sub>—</sub> | — |  |
| `feishu_sector_tracker_sync.py` | 飞书「板块追踪」：每个行业/板块/概念选主板非ST高弹性票，展示板块与个股当前历史分位。 | —<br><sub>—</sub> | — |  |
| `feishu_shadow_sync.py` | 飞书「前向对照」页签：两个前向纸面账户（组名 train_net / stock_bull_7_28_56）。 | —<br><sub>—</sub> | — |  |
| `feishu_strategy_library_sync.py` | 飞书「策略实验清单」页签：列出已测试的买卖点/参数/风控策略，标出当前应用（✅）。 | —<br><sub>—</sub> | — |  |
| `feishu_trades_sync.py` | 飞书「逐笔明细」页签：实盘真实成交 + 回测已平仓逐笔，按买入日倒序（近的在上）。 | —<br><sub>—</sub> | — |  |
| `fetch_basic_panel.py` | 拉取 `daily_basic` 的估值/股息/总市值面板（2022 起全历史）。 | —<br><sub>—</sub> | — |  |
| `fetch_cash_alt.py` | 抓取空仓资金替代工具的日线（ETF）：纳指100 / 纳指科技 / 国债 / 货币。 | —<br><sub>—</sub> | — |  |
| `fetch_cash_alt2.py` | 补充抓取 30 年国债 ETF 511090（及 10 年国债 511260）日线。 | —<br><sub>—</sub> | — |  |
| `fetch_cash_alt3.py` | 抓取空仓资金候选：黄金 / 银行 / 白酒 / 消费 ETF 日线。 | —<br><sub>—</sub> | — |  |
| `fetch_concept_etf.py` | 概念 → 对应 ETF 映射（同名/近名，取规模最大=近40日成交额最大）。 | —<br><sub>—</sub> | — |  |
| `fetch_events.py` | 拉取财报事件：业绩预告(forecast) / 业绩快报(express)。 | —<br><sub>—</sub> | — |  |
| `fetch_sw_l1.py` | 拉取申万一级行业：成员（index_member_all）+ 日线（sw_daily），供板块层使用。 | —<br><sub>—</sub> | — |  |
| `fetch_theme_data.py` | 拉取精选主题的 ETF 日线 + 成分股（概念成员），供主题层回测使用。 | —<br><sub>—</sub> | — |  |
| `fetch_theme_etf.py` | 生成精选主题 → 最大 ETF 映射（config/theme_etfs.py 的自动候选）。 | —<br><sub>—</sub> | — |  |
| `fetch_ths_all.py` | 全量拉取 THS 指数（四类：N概念/I行业/S特色/TH主题）的日线与成分。 | —<br><sub>—</sub> | — |  |
| `gap_param_validation.py` | 补齐：D7 后尚未验证的参数（买点阈值 / 过滤 / 执行）在当前基准 77/+860.63% 上跑单因素 A/B。 | —<br><sub>—</sub> | — |  |
| `gen_data_manifest.py` | 生成本地数据资产清单：data/MANIFEST.json + docs/DATA_MANIFEST.md。 | —<br><sub>—</sub> | data/minute/by_stock/ |  |
| `gen_strategy_library_doc.py` | 从 docs/STRATEGY_LIBRARY.json 生成 docs/STRATEGY_LIBRARY.md。 | —<br><sub>—</sub> | — |  |
| `grid_ma_vol2.py` | 补齐 MA(3~10)×VOL(1.0/1.5) 缺失组合（此前误用 MA7 结果填充），再出完整网格。 | —<br><sub>—</sub> | — |  |
| `grid_ma_vol_full.py` | MA3~10 × VOL 1.0~1.6 完整二维网格：补齐缺失格（28 个），复用已有结果。 | —<br><sub>—</sub> | — |  |
| `health_equity_ridge.py` | 「每日 1 只 + 次日开盘买 + T+3 收盘卖」净值序列（持仓槽位 + 现金账户）。 | —<br><sub>—</sub> | — |  |
| `holding_period.py` | 持有期扫描：同一批 Ridge Top1 信号，只改退出时间。 | —<br><sub>—</sub> | — |  |
| `idle_bond_etf_test.py` | 空仓资金：国债类 ETF 对比（511010 / 511090 / 511260 / 511880 / 现金）。 | —<br><sub>—</sub> | — |  |
| `idle_bond_risk.py` | 国债 ETF 风险细节：自身回撤区间、与策略相关性、最差单日、2022-2026 年度收益。 | —<br><sub>—</sub> | — |  |
| `idle_cash_detail.py` | 空仓资金利用：情景细化（分年 / 溢价与摩擦敏感性 / 半仓纳指）。 | —<br><sub>—</sub> | — |  |
| `idle_cash_etf_test.py` | 空仓资金利用测试：空仓日改持 ETF（纳指100 / 纳指科技 / 国债 / 货币）vs 现金。 | —<br><sub>—</sub> | — |  |
| `intraday_10min_fixed.py` | 修复单位后：10/30 分钟盘中卖出 overlay + 缓冲变体。 | —<br><sub>—</sub> | — |  |
| `llm_factor_miner.py` | LLM 驱动的因子挖掘：由模型（LLM）提出公式，程序严格检验。 | —<br><sub>—</sub> | — |  |
| `llm_pick_compare.py` | 三方同口径对比：c_all3 / 直接 LLM / 上证指数（T+1 开盘买、T+3 开盘卖）。 | —<br><sub>—</sub> | — |  |
| `mkt_amt_sweep.py` | 市场成交额门槛扫描：--market-amt-min-yi 0/10000/12000/15000/16000/17000/18000/20000 亿。 | —<br><sub>—</sub> | — |  |
| `mkt_amt_sweep_low.py` | 市场成交额门槛：低档位扫描（2000~6000 亿）+ 各年上证成交额分布。 | —<br><sub>—</sub> | data/backtest/cache/ |  |
| `nextday_pick.py` | 次日收益选股：T 日收盘出信号 → T+1 开盘买入 → T+2 开盘卖出（T+1 制度约束）。 | —<br><sub>—</sub> | — |  |
| `normalize_minutes.py` | 分钟 parquet 规范化：全局时间升序 + 去重 + float32 + 生成 MANIFEST。 | —<br><sub>—</sub> | — |  |
| `org_status.py` | 六环节状态扫描：把「和机构的差距」变成可跟踪的指标。 | —<br><sub>—</sub> | — |  |
| `paper_record.py` | v7 模拟盘记录：把当日 pick_v7 结果写入 data/live/paper_v7.json（幂等）。 | —<br><sub>—</sub> | — |  |
| `param_plateau_test.py` | 参数平台检验（预注册判据），防止「扫参选单点峰」当成优化。 | —<br><sub>—</sub> | — |  |
| `param_robustness.py` | 参数扰动稳健性重跑（新口径 tail30_local=1）。10 组单参数 ±1 步 + 6 组联合。 | —<br><sub>—</sub> | — |  |
| `parity_v7.py` | 实盘↔回测 **parity 校验**：同一天、同参数，两侧选出的候选必须一致。 | —<br><sub>—</sub> | — |  |
| `pit_lookahead.py` | 严格同池对照：只把「成分时点」从当前快照换成 PIT，量化前视值多少收益。 | —<br><sub>—</sub> | — |  |
| `placebo_seeds.py` | 安慰剂扩样：--rank random 种子 11~25（WorkBuddy 已跑 1~10），对比策略 112/+886.63%。 | —<br><sub>—</sub> | — |  |
| `pool_universe_test.py` | 验证：选股池放宽到「主板+创业板+科创板（只排除 ST 与北交所）」是否仍适用。 | —<br><sub>—</sub> | — |  |
| `portfolio_h.py` | 把「每日 1 个信号 + 持有 H 天」按**真实组合**口径重算（资金分 H 份）。 | —<br><sub>—</sub> | — |  |
| `prefetch_intraday.py` | 预取盘中扫描所需分钟数据：上证指数 + 持仓期各行业 ETF（按 (code, day) 抓，跳过已有缓存）。 | —<br><sub>—</sub> | data/backtest/cache/ |  |
| `preopen_guard.py` | 盘前自愈检查（2026-11-03，对冲客户端调度抖动）。 | —<br><sub>—</sub> | — |  |
| `qfq_sweep_robust.py` | QFQ 基准补齐：板块跌幅阈值邻域(4) + 参数扰动 16 组。串行 2 并发。 | —<br><sub>—</sub> | — |  |
| `rank_ability.py` | 测「挂单池内的排序能力」—— 排第 1 的票，真的比排第 4 的票更好吗？ | —<br><sub>—</sub> | — |  |
| `rank_adaptive.py` | 排序键的「在线自适应」检验 —— 用已实现的历史收益动态挑排序键（bandit 思路）。 | —<br><sub>—</sub> | — |  |
| `rank_mfe_study.py` | 在**现有策略的推荐名单内**做排序研究：哪些特征能识别「推荐后 1–5 天就会拉升」的票。 | —<br><sub>—</sub> | — |  |
| `regime_test.py` | 按「环境档位」分组，看不同市场环境下的实际收益 —— 择时是否比选股更有效。 | —<br><sub>—</sub> | — |  |
| `research_data_inventory.py` | Inventory of Tushare/local data actually available to this token. | —<br><sub>—</sub> | — |  |
| `research_exec_sweep.py` | 执行口径扫描：持有天数 × 止损 × 退出时点 × 信号过滤（2026-11-26）。 | —<br><sub>—</sub> | — |  |
| `research_fillable_rank.py` | Execution-aware ranking: fill probability * net executable return. | —<br><sub>—</sub> | — |  |
| `research_first_limit_event.py` | Event test: buy top first-limit-probability names next open, hold1. | —<br><sub>—</sub> | — |  |
| `research_fixed_composite.py` | Fixed economic-prior composites; no per-year factor selection. | —<br><sub>—</sub> | — |  |
| `research_flow_factors_2026.py` | 2026 H1->H2 test: margin / northbound / dragon-tiger / block trade factors. | —<br><sub>—</sub> | — |  |
| `research_impact_vs_nextday.py` | 检验「新闻影响力」与「次日题材涨跌」的关系（2026-11-17）。 | —<br><sub>—</sub> | — |  |
| `research_llm_rank.py` | LLM 选股增强：在模型 top-N 候选里用大模型重排（2026-11-26）。 | —<br><sub>—</sub> | — |  |
| `research_llm_theme.py` | LLM 题材层选股：让大模型从当日新闻判断题材强弱（2026-11-26）。 | —<br><sub>—</sub> | — |  |
| `research_loop.py` | 持续研究循环：按优先级采样配置 → 回测 → 记录 → 与线上基准比较。 | —<br><sub>—</sub> | — |  |
| `research_market_theme_pool.py` | 市场题材热度榜 + 与现有 12 题材池的对照（2026-11-16）。 | —<br><sub>—</sub> | — |  |
| `research_new_factors_2026.py` | 2026 H1->H2 exploratory test of new data factors: moneyflow / cyq / stk_factor. | —<br><sub>—</sub> | — |  |
| `research_news_impact.py` | 新闻影响力排序 vs 现口径（插入顺序/条数）对照（2026-11-17）。 | —<br><sub>—</sub> | — |  |
| `research_open_auction.py` | Next hypothesis: T+1 open auction/承接, 1-day hold (T+1 open -> T+2 open). | —<br><sub>—</sub> | — |  |
| `research_overnight_entry.py` | 隔夜美股条件挂单回测 v2（2026-11-17）。 | —<br><sub>—</sub> | — |  |
| `research_rank_top1_top3.py` | Ranking-only test: Top1 vs Top3, several rankers, long OOS + 2026 holdout. | —<br><sub>—</sub> | — |  |
| `research_regime_exit.py` | Regime-close forced exit test for the positive candidate. | —<br><sub>—</sub> | — |  |
| `research_regime_filter.py` | Small pre-specified filter grid on the regime-dist60 candidate. | —<br><sub>—</sub> | — |  |
| `research_regime_sensitivity.py` | Sensitivity/robustness for the positive regime-dist60 candidate. | —<br><sub>—</sub> | — |  |
| `research_stage_vs_nextday.py` | 检验「题材阶段标签」是否预示次日表现（2026-11-17）。 | —<br><sub>—</sub> | — |  |
| `research_theme_heat_momentum.py` | 题材「热度→次日」关系：动量还是反转（2026-11-17）。 | —<br><sub>—</sub> | — |  |
| `research_theme_rotation.py` | 2026 theme-rotation test: THS concept momentum -> member stock Top1/Top3. | —<br><sub>—</sub> | — |  |
| `research_up_picks.py` | 评估「UP 主选股/ETF 推荐」的持有 1~3 日效果（T+1 开盘买入口径）。 | —<br><sub>—</sub> | — |  |
| `research_us_filter.py` | 「隔夜美股涨才开盘买」过滤器回测（2026-11-17）。 | —<br><sub>—</sub> | — |  |
| `research_value_diversify.py` | 价值族组合构建试验：同行业最多 1/2/3/10 只（2026-11-16）。 | —<br><sub>—</sub> | — |  |
| `research_value_gate_robust.py` | 价值族择时闸门稳健性：把 MA 窗口换成 20/40/60/80/120，看结论是否只在 MA60 成立。 | —<br><sub>—</sub> | — |  |
| `research_value_rank.py` | 价值族排序键试验：综合分 / ROE 分位 / 低 PE（2026-11-16）。 | —<br><sub>—</sub> | — |  |
| `research_value_style.py` | 价值族风格归因：市值 / 波动 / 行业 / 年份 × 未来 20 日超额（2026-11-16）。 | —<br><sub>—</sub> | — |  |
| `research_walkforward.py` | Walk-forward research: low-turnover Top1, T+1 open -> T+3 open excess. | —<br><sub>—</sub> | — |  |
| `research_walkforward_selection.py` | Walk-forward factor selection: choose factor/sign using prior years only. | —<br><sub>—</sub> | — |  |
| `score_gate.py` | 预测超额阈值闸门：只在模型有正期望时出手。 | —<br><sub>—</sub> | — |  |
| `sentiment_component_study.py` | 情绪分「分项升级」可行性检验：现有 4 分项 vs THS 特色指数。 | —<br><sub>—</sub> | — |  |
| `shape_scan_domain.py` | 在**可成交域内**系统扫描 K 线/量价形态，IS/OOS 双窗口筛选。 | —<br><sub>—</sub> | — |  |
| `short_hold_eval.py` | 兼容入口：短打评估唯一实现已迁到 `scripts/short_optimize.py`。 | —<br><sub>—</sub> | — |  |
| `sr_levels.py` | 支撑/压力位阶计算器（收盘口径，可复现）。 | —<br><sub>—</sub> | — |  |
| `stop_loss_test.py` | 灾难性止损测试：--stop-loss 10 / 12 / 15（收盘价触发，次日开盘卖）。 | —<br><sub>—</sub> | — |  |
| `strategy_oversold_compare.py` | 冲高回调 vs 超跌反弹：同一行情、同一费用、同一仓位的对照回测。 | —<br><sub>—</sub> | — |  |
| `sweep_report.py` | 把 `reports/v7_sweep_*.json` 汇总成 markdown 表（含基准行与"相对基准"列）。 | —<br><sub>—</sub> | — |  |
| `sweep_v7.py` | v7 参数批量寻优器（顺序跑、可续跑、每个变体单独落盘）。 | —<br><sub>—</sub> | — |  |
| `tail30_sweep_report.py` | 汇总尾盘30分钟阈值扫描结果（读取 research/rebuild/tail30_*.json，生成合并报告）。 | —<br><sub>—</sub> | — |  |
| `tailscale_auth_bridge.py` | Tailnet login bridge: set DSH auth cookie for the Tailscale hostname. | —<br><sub>—</sub> | — |  |
| `test_gap_fillrate.py` | 测「外盘大涨日 → 低吸单成交率」。 | —<br><sub>—</sub> | — |  |
| `theme_etf_watch.py` | （无 docstring） | —<br><sub>—</sub> | — |  |
| `track_recommend.py` | 每日推荐跟踪台账：跟踪**顶部推荐**（`action.orders.rows`，与 3 仓等权线上执行同口径）。 | —<br><sub>—</sub> | — |  |
| `tushare_mcp_client.py` | Auxiliary Tushare MCP client (HTTP Streamable MCP). | —<br><sub>—</sub> | — |  |
| `update_stk_factor.py` | Incremental/resumable update for the Tushare stk_factor_pro panel. | —<br><sub>—</sub> | — |  |
| `v7_entry_exec.py` | 买入执行价实验：开盘市价 vs 10:00 市价 vs 限价(-δ)→10:00 兜底。 | —<br><sub>—</sub> | — |  |
| `v7_etf_adjustment.py` | ETF corporate-action sensitivity for the two sector variants that substitute ETF proxies. | —<br><sub>—</sub> | reports/v7_sector_comparison/ |  |
| `v7_frontier_regime.py` | Replay the preregistered, one-parameter market and sector filters against a v7 baseline. | —<br><sub>—</sub> | reports/v7_frontier/regime/ |  |
| `v7_position_add.py` | 维护 v7 持仓台账（data/live/v7_positions.json）。 | —<br><sub>—</sub> | — |  |
| `vol20_pullup_study.py` | 波动率分组：推荐后 1–5 天内「拉升」概率。 | —<br><sub>—</sub> | — |  |
| `weibo_chrome_feed.py` | Chrome抓微博股市频道（不用API）。 | —<br><sub>—</sub> | — |  |
| `weibo_intraday_scan.py` | 盘中微博扫描：每10分钟取最新帖子，OCR+LLM判断是否为前瞻推荐，更新飞书表。 | —<br><sub>—</sub> | — |  |
| `weibo_llm_intent.py` | LLM逐帖判定微博意图：只保留forward_buy前瞻推荐，排除持仓回顾/已赚/落袋/热门整理/连板/新闻。 | —<br><sub>—</sub> | — |  |
| `weibo_overnight_collect.py` | 微博认证财经博主 17:00-08:00 轮询采集：最新帖子/图片OCR/评论/持仓线索。 | —<br><sub>—</sub> | — |  |
| `weibo_reco_filter.py` | 从隔夜微博原帖中只筛“博主明确推荐/实盘操作”，排除热门股整理/连板/龙虎榜数据。 | —<br><sub>—</sub> | — |  |
| `weibo_stock_discovery.py` | 按股票名反查微博作者，发现未认证实盘博主。 | —<br><sub>—</sub> | — |  |
| `weibo_topic_feed.py` | 微博话题/超话内容流采集（A股/股票/股市），发现博主与图片。 | —<br><sub>—</sub> | — |  |

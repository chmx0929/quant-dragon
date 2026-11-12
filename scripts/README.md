# `scripts/` 活性清单（自动生成，请勿手改）

> 由 `scripts/gen_scripts_index.py` **机械生成**（生成日 2026-11-12）。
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

**统计**：共 **137** 个脚本 —— A 线上活跃 **23** / B 工具活跃 **82** / C 疑似孤儿 **32**。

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
- `DAILY_PIPELINE` 是**人为维护**的清单：它无法自动推导（提示词在应用侧）。
  若每日流水线增删了脚本，必须同步改生成器 —— 否则 A 档会失真。
- 分类结果依赖目录结构约定（`LIVE_DIRS` / `DOC_FILES` / `AUTOMATION_DIR`），约定变了要同步改生成器。

---

## A 档 · 线上活跃（23 个）

每日流水线明列 / 执行记录提及 / 选股链路代码引用 —— **删了线上会坏**

| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |
|:--|:--|:--|:--|:--|
| `__init__.py` | scripts —— 可直接执行的入口脚本集合。 | <b>强制</b>：包标记：`import scripts.<x>` 依赖它，**不可删**<br><sub>scripts/build_expert_advice_r7_report.py、scripts/deep_alpha.py</sub> | — |  |
| `auto_optimize.py` | 自迭代策略优化器 —— 自动跑批量配置、多窗口评估、台账记录、排行榜。 | auto<br><sub>26801bec</sub> | — |  |
| `backtest_ab_tx.py` | 可交易性约束回测：把「理论收益」压成「实盘可执行收益」。 | live、code、doc<br><sub>quant/backtest/short_horizon.py</sub> | data/backtest | ✓ |
| `backtest_plan_portfolio.py` | 组合层「照着下单」回测 —— 唯一一个把**真实下单规则**和**资金约束**放在一起的模拟。 | live、code、doc<br><sub>engine/pick.py、quant/news/llm_theme.py、quant/screen/domain.py</sub> | data/backtest | ✓ |
| `build_playbook.py` | 交易计划书生成器 —— 把「研究结论」变成「照着下单的清单」。 | <b>强制</b>：每日流水线：每日计划书（自动化记录：交付 `reports/playbook-<date>.html`）<br><sub>e4f5a7e4、engine/pick.py</sub> | data/backtest、data/limit_up、data/member_snapshots、data/news | ✓ |
| `check_data.py` | 日线缓存体检与清洗 + ★ 上游内容合理性闸门。 | <b>强制</b>：每日流水线：P1-1 已接入**每日自动化第二步**（上游内容合理性闸门）<br><sub>e4f5a7e4</sub> | data/member_snapshots、data/stages | ✓ |
| `check_freshness.py` | 数据新鲜度体检 —— 回答「这次 playbook 是基于最新数据跑的吗」。 | <b>强制</b>：每日流水线：出报告前的数据新鲜度门（纪律 13）<br><sub>e4f5a7e4</sub> | data/limit_up |  |
| `concept_ladder.py` | 概念板块涨停梯队：龙头 / 中军 / 连板结构。 | auto<br><sub>418eaa57</sub> | — |  |
| `daily_guard.py` | 每日任务心跳与失败告警（P1-E，2026-10-01）。 | <b>强制</b>：每日流水线：每日心跳 + 失败告警；另有**独立看门狗**自动化<br><sub>5ad33aa8、6cd65db2、e4f5a7e4</sub> | data/live | ✓ |
| `daily_panorama.py` | 一键流水线：项目选股 → Tushare 个股研究 → 最终买卖结论。 | <b>强制</b>：每日流水线：**自动化唯一入口**（2026-11-05 起 08:05）：engine.pick 选股 → Tushare 27 接口取数 → 四硬条件结论 → 交付 `reports/panorama-<date>.html`<br><sub>8c7c5b5e、e4f5a7e4</sub> | reports/panorama-{ctx[/ | ✓ |
| `gen_scripts_index.py` | P2-3 `scripts/` 活性清单生成器（2026-10-04）。 | auto、code、doc<br><sub>8c7c5b5e、e4f5a7e4、f0d20b40</sub> | — | ✓ |
| `low_absorb.py` | 板块「初期低吸」候选人 —— 买还没涨停的，而不是追已经涨停的。 | live、code、doc<br><sub>engine/theme_pick.py</sub> | data/levels | ✓ |
| `merge_news.py` | 消息面归一化 / 去重 / 追加落盘工具。 | live、code<br><sub>quant/news/pipeline.py</sub> | — |  |
| `org_status.py` | 六环节状态扫描：把「和机构的差距」变成可跟踪的指标。 | auto<br><sub>e777f2e7</sub> | — |  |
| `pick_table.py` | 个股推荐总表（唯一展示口径）——把「舆情推导 + 梯队信息 + 四条硬条件」压进同一张 Markdown 表。 | auto、code、doc<br><sub>8c7c5b5e、e4f5a7e4</sub> | data/live/ | ✓ |
| `pit_theme_tags.py` | 回补历史「每日活跃题材 → 成分股」PIT 面板（kpl_list.theme，按月切分）。 | live、code<br><sub>quant/theme_pit.py</sub> | — | ✓ |
| `preopen_guard.py` | 盘前自愈检查（2026-11-03，对冲客户端调度抖动）。 | auto<br><sub>7466e09a</sub> | — |  |
| `quant_system.py` | quant-dragon 每日选股与推送系统 · 统一运行入口。 | auto、live、code、doc<br><sub>418eaa57、quant/notify.py</sub> | — | ✓ |
| `selftest.py` | 回归自检 —— 全项目单元级 + 行为级断言，不联网。 | auto、live、code、doc<br><sub>e4f5a7e4、datahub/freeze.py</sub> | data/backtest、data/levels、data/live、data/news/backfill/ | ✓ |
| `settle_playbook.py` | 实盘结算闭环（P1-D，2026-10-01）—— 把「建议」变成「可检验的记录」。 | <b>强制</b>：每日流水线：实盘结算闭环（每日推进 pending→closed）<br><sub>scripts/build_expert_advice_r5_report.py、scripts/build_sample_report.py</sub> | — | ✓ |
| `smoke.py` | 端到端冒烟测试（P1-F，2026-10-01）—— 补上「单元级自检」抓不到的跨模块缺陷。 | <b>强制</b>：每日流水线：端到端冒烟（自动化记录：`smoke 33/33`）<br><sub>e4f5a7e4</sub> | — | ✓ |
| `snapshot_members.py` | 成分股快照（P0-A 治本路径）—— 为未来的 point-in-time 回测攒历史。 | <b>强制</b>：每日流水线：每日成分快照（P0-A 前视偏差的治本路径）<br><sub>scripts/build_audit_round2_report.py、scripts/daily_panorama.py</sub> | — | ✓ |
| `track_recommend.py` | 每日推荐跟踪台账：跟踪**顶部今日推荐**（action.orders.rows）。 | auto、code<br><sub>9ee626c0、d4a63508</sub> | — |  |

## B 档 · 工具活跃（82 个）

被脚本互引 / README·FINDINGS 收录 / 自检覆盖 —— **删了丢可复现性**

| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |
|:--|:--|:--|:--|:--|
| `ab_ths_index.py` | 同花顺题材指数匹配的 A/B 验证器（2026-10-13 新增）。 | <b>强制</b>：同花顺题材指数匹配的 A/B 验证器（2026-10-13 修 P0「用海外指数判 A 股板块」时新增）。**需联网**、手动运行，不进每日流水线；但改 `quant/ths_concept/` 或 `quant/limit_up/ths_index.py` 后必须跑一次（等价于 `scripts/backtest_*.py` 那一档工具）<br><sub>scripts/audit_label_sources.py、scripts/gen_scripts_index.py</sub> | — |  |
| `alpha158.py` | Alpha158 规格因子库（156 个量价因子 + 6 个资金/筹码因子 = 162）。 | code<br><sub>scripts/deep_alpha158.py</sub> | — |  |
| `alpha_rank.py` | 次日 top1 选股 v2：Alpha101 风格特征集（~45 个）+ LightGBM **LambdaRank**。 | code<br><sub>scripts/portfolio_h.py</sub> | — |  |
| `analyze_capacity.py` | 容量-成本曲线：这套策略在多大资金下还能成立？ | doc<br><sub>—</sub> | — |  |
| `audit_label_sources.py` | 股票标签来源审计 —— 系统里到底有「几套标签」，统一到同花顺意味什么。 | <b>强制</b>：★ 股票标签来源审计（2026-10-13 新增，回应「排查全部股票标签/行业/概念，统一采用同花顺题材概念标签，一股多标签」）：**只读、离线**（输入为已落盘产物，不联网、不写线上），产出 `data/backtest/label_audit.json` + `reports/label-audit-<date>.html`。盘点 5 套标签体系（kpl 题材 / Tushare 行业 / 消息词典 / 同花顺指数成分 / 新增信息层）并**现算**其冲突与多标签分布。改标签口径后应重跑<br><sub>scripts/gen_scripts_index.py、scripts/selftest.py</sub> | — | ✓ |
| `backfill_news.py` | 历史政策消息回补 —— 把 tushare `major_news` 拉成本项目 `news_<date>.jsonl` 格式。 | code、doc<br><sub>scripts/backtest_news_driven.py、scripts/build_news_backtest_report.py</sub> | data/news | ✓ |
| `backtest_ab_v2.py` | P0 全板块全时段复核（高效版）：追涨停 vs 低吸放量。 | code、doc<br><sub>scripts/build_audit_report.py、scripts/build_intraday_report.py</sub> | data/backtest | ✓ |
| `backtest_exec_reality.py` | 执行现实性敏感性：主路径在「更保守的成交假设」与「容量约束」下还成立吗？ | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `backtest_feasible_gate.py` | 研究：风险预算闸门（`feasible`）到底有没有意义 —— 正面对照实验。 | code、doc<br><sub>scripts/build_feasible_gate_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `backtest_news_driven.py` | 消息驱动选股 —— **跨期样本外回测**（2026-10-01 新建）。 | code、doc<br><sub>scripts/backtest_exec_reality.py、scripts/build_expert_advice_r5_report.py</sub> | data/backtest、data/news | ✓ |
| `backtest_orderflow.py` | 挂单口径回测 —— 用「你真正会下的单」重算收益。 | code、doc<br><sub>scripts/backtest_exec_reality.py、scripts/backtest_feasible_gate.py</sub> | data/backtest | ✓ |
| `backtest_portfolio.py` | 组合层回测：把「逐笔统计」升级成「资金曲线」。 | code、doc<br><sub>scripts/backtest_exec_reality.py、scripts/backtest_feasible_gate.py</sub> | data/backtest | ✓ |
| `backtest_queqiao.py` | 「鹊桥相会」战法实证检验（2026-10-12）—— 把一段经验描述变成可证伪的命题。 | code<br><sub>scripts/backtest_queqiao_intraday.py、scripts/build_queqiao_report.py</sub> | data/backtest | ✓ |
| `backtest_queqiao_intraday.py` | 鹊桥相会 · **分钟级**检验（2026-10-12）—— 只测日线测不到的三件事。 | code<br><sub>scripts/build_queqiao_intraday_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `backtest_report.py` | 生产策略完整回测报告：逐笔、资金曲线、分年/分月、回撤持续期。 | code<br><sub>scripts/capacity_study.py、scripts/ensemble_stability.py</sub> | — |  |
| `backtest_short_horizon.py` | 离线比较 1/2/3 日低吸策略；只用训练期选持有期，留出期检验并允许空仓。 | code、doc<br><sub>tests/test_short_horizon.py</sub> | — |  |
| `backtest_theme_geometry.py` | 题材池**几何**敏感性扫描（离线研究，**不改线上**）。 | <b>强制</b>：题材池**几何**敏感性扫描（2026-10-13 新增）：一次建宇宙 plan、再按 `theme` 字段切片，在同一窗口上跑 `count_lo × count_hi × topN` 网格，并给出边际效应与 IS/OOS 稳健性。**只读、离线**，产物落 `data/backtest/theme_geometry_ab.json`。★ 内置**可证伪性校验**：切片结果必须与「同一子集单独建 plan」逐位一致，否则退出码 1<br><sub>scripts/build_theme_geometry_report.py、scripts/gen_scripts_index.py</sub> | — | ✓ |
| `backtest_theme_multilabel.py` | 题材**多标签** A/B 回测（2026-10-13，离线只读）。 | <b>强制</b>：★ 题材**多标签** A/B 回测（2026-10-13 新增，回应「一股可以多个题材」）：池 `S_single`（每股只贡献第 1 个题材名＝改动前）vs 池 `M_multi`（每股贡献全部题材名＝改动后），唯一变量是「第 2+ 题材是否进池」。**只读、离线**，产物落 `data/backtest/theme_multilabel_<s>_<e>.json`；含逐笔对照（键＝股票×进场日下标）与「只会出现在 M 的笔」的边际表现。★ 内置一致性断言：本地模拟与 `run_one` 笔数不等即退出码 4。改 `_ladder_themes` 或 kpl 题材分隔口径后应重跑<br><sub>scripts/build_theme_multilabel_report.py、scripts/gen_scripts_index.py</sub> | — | ✓ |
| `backtest_theme_source.py` | 题材来源 A/B 回测（离线研究，**不改线上**）。 | <b>强制</b>：题材来源 A/B 回测（2026-10-13 新增）：比较「回测现状（同花顺概念 Top-40）」/「线上式（kpl 标签映射）」/「同花顺概念全库」三套题材池的候选与收益。**只读、离线**，产物落 `data/backtest/theme_source_ab.json`；改 `scripts/backtest_ab_tx.pick_themes` 或题材口径后应重跑<br><sub>scripts/audit_label_sources.py、scripts/backtest_theme_multilabel.py</sub> | — | ✓ |
| `backtest_thursday_tp8.py` | 专项回测：每周四收盘价买入推荐股 · +8% 止盈 · 持有 5 个交易日到期卖出。 | code<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `backtest_walkforward.py` | 滚动窗口样本外检验 —— 「72 配置择优」到底有没有预测力？ | code、doc<br><sub>scripts/build_expert_advice_r6_report.py、scripts/build_portfolio_report.py</sub> | data/backtest | ✓ |
| `build_audit_report.py` | 生成「项目扫描 + 专家团会诊」HTML 报告。 | doc<br><sub>—</sub> | — |  |
| `build_audit_round2_report.py` | 专家团审计 Round 2 交付报告（2026-10-01）。 | code<br><sub>scripts/build_expert_advice_r6_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_audit_round3_report.py` | 第三轮工程审计报告（2026-10-01）—— reports/audit-round3-<date>.html。 | code<br><sub>scripts/gen_scripts_index.py、scripts/selftest.py</sub> | — | ✓ |
| `build_buy_zone_report.py` | 买区几何寻优交付报告（2026-10-01，Round 3）。 | code、doc<br><sub>scripts/build_expert_advice_r6_report.py</sub> | data/backtest |  |
| `build_concept_map.py` | 构建「股票 ↔ 同花顺概念指数」双向映射，供题材强度/缺口检测使用。 | code<br><sub>scripts/hot_themes.py</sub> | — |  |
| `build_evidence.py` | 汇总五位成员的 evidence_handoff,生成 .pd-team-evidence.json(供 validate_evidence.py 校验)。 | code<br><sub>scripts/build_audit_report.py、scripts/build_expert_advice_r6_report.py</sub> | — |  |
| `build_expert_advice_r4_report.py` | 专家团优化建议清单（Round 4 · 2026-10-03）—— reports/expert-advice-round4-<date>.html。 | code、doc<br><sub>scripts/selftest.py</sub> | reports/playbook_20260930.json | ✓ |
| `build_expert_advice_r5_report.py` | 专家团优化建议清单（Round 5 · 2026-10-04）—— reports/expert-advice-round5-<date>.html。 | code、doc<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `build_expert_advice_r6_report.py` | 专家团优化建议清单（Round 6 · 2026-10-06）—— reports/expert-advice-round6-<date>.html。 | code、doc<br><sub>scripts/selftest.py</sub> | reports/expert-advice-round5-20261004.html | ✓ |
| `build_expert_advice_r7_report.py` | Round 7 专家团优化建议报告（缺陷审计：运行时边界 / 冻结盲区 / 闸门可证伪性）。 | code<br><sub>scripts/build_portfolio_report.py、scripts/selftest.py</sub> | data/concepts/、data/intraday/、data/levels/、data/limit_up/、data/live/、data/member_snapshots/ | ✓ |
| `build_feasible_gate_report.py` | 研究报告：风险预算闸门（`feasible`）到底有没有意义。 | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_fund_panel.py` | 构建全市场财务/估值面板，供回测的「基本面门闸」使用（2026-11-03）。 | code<br><sub>scripts/backtest_plan_portfolio.py</sub> | — |  |
| `build_fund_snap.py` | 构造 PIT「硬条件」快照：{date: {code: n_pass}}，n_pass ∈ 0..3。 | code<br><sub>scripts/backtest_plan_portfolio.py</sub> | — |  |
| `build_horizon_study_report.py` | 持有期（标签期限）维度研究报告 —— 「期限甜区」到底找不找得到？ | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_intraday_report.py` | 生成第四轮交付报告：分时级买点细化 + 全样本 A/B 复核。 | code、doc<br><sub>scripts/build_audit_round3_report.py、scripts/build_expert_advice_r6_report.py</sub> | — | ✓ |
| `build_live_report.py` | 生成「盘中实盘操作建议」HTML 报告。 | code、doc<br><sub>scripts/build_expert_advice_r6_report.py、scripts/selftest.py</sub> | — | ✓ |
| `build_main_path_report.py` | 主路径定稿报告 —— 96 组合网格寻优 + 样本外验证（2026-10-01 · 同源口径）。 | code、doc<br><sub>scripts/build_portfolio_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_news_backtest_report.py` | 消息驱动选股 —— 样本外回测报告（2026-10-01）。 | code、doc<br><sub>scripts/build_portfolio_report.py、scripts/selftest.py</sub> | — | ✓ |
| `build_p1_report.py` | P1 验证报告：线上 `low_absorb` 完整规则回测。 | doc<br><sub>—</sub> | data/backtest |  |
| `build_pd_consult_report.py` | 按「会诊过程与最终输出协议」生成专家团会诊结论报告（HTML）。 | doc<br><sub>—</sub> | — |  |
| `build_pd_evidence.py` | 把 PD 专家团各成员的交接 JSON 合并为事实闸门可校验的证据包。 | doc<br><sub>—</sub> | — |  |
| `build_portfolio_report.py` | 组合层回测报告：把「逐笔统计」变成「资金曲线」，并回答"该投多少本金"。 | code、doc<br><sub>scripts/ab_ths_index.py、scripts/audit_label_sources.py</sub> | data/backtest | ✓ |
| `build_pos_cap_report.py` | 仓位上限扫描结论报告（2026-10-02）—— reports/pos-cap-sweep-<date>.html。 | code、doc<br><sub>scripts/selftest.py</sub> | — | ✓ |
| `build_queqiao_intraday_report.py` | 研究报告：「鹊桥相会」分钟级检验（2026-10-12）。 | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_queqiao_report.py` | 研究报告：「鹊桥相会」战法到底成不成立（2026-10-12）。 | code<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `build_sample_ledger.py` | 实盘样本台账 + 偏差追踪（A-1，2026-10-11）—— 把结算事实变成**看得见**的东西。 | code、doc<br><sub>scripts/build_sample_report.py、scripts/selftest.py</sub> | data/backtest、data/live | ✓ |
| `build_sample_report.py` | 交付报告：实盘样本台账与偏差追踪（A-1，2026-10-11）。 | code、doc<br><sub>scripts/selftest.py</sub> | data/live | ✓ |
| `build_theme_geometry_report.py` | 题材池几何敏感性报告 —— reports/theme-geometry-<date>.html。 | <b>强制</b>：题材池几何敏感性报告构建器（读 `data/backtest/theme_geometry_ab.json`，数字现算、不手抄）。与 `build_theme_source_report.py` 同档：**手动运行**，不进每日流水线<br><sub>scripts/gen_scripts_index.py</sub> | — |  |
| `build_theme_hhi.py` | 生成「题材 → 成分股行业集中度(HHI)」缓存，供排除闸门使用。 | doc<br><sub>—</sub> | — |  |
| `build_theme_multilabel_report.py` | 题材**多标签** A/B 报告 —— reports/theme-multilabel-<date>.html。 | <b>强制</b>：题材多标签 A/B 报告构建器（读 `data/backtest/theme_multilabel_<s>_<e>.json`，数字现算、不手抄）。与 `build_theme_geometry_report.py` 同档：**手动运行**，不进每日流水线。★ 必须交代「代价（回撤变差）+ 差值未越 1 个标准误 + 两池非独立样本」（纪律 18；selftest 有对应断言）<br><sub>scripts/gen_scripts_index.py</sub> | — |  |
| `build_theme_source_report.py` | 题材来源 A/B 报告 —— reports/theme-source-<date>.html。 | <b>强制</b>：题材来源 A/B 报告构建器（读 `data/backtest/theme_source_ab.json`，数字现算、不手抄）。与 `build_audit_round3_report.py` 同档：**手动运行**，不进每日流水线<br><sub>scripts/gen_scripts_index.py</sub> | — |  |
| `build_walkforward_report.py` | 滚动窗口样本外检验报告。 | doc<br><sub>—</sub> | data/backtest |  |
| `cont_rate.py` | 次日续板率探针（**只读**）—— R9 全会唯一「有统计功效」的外生状态变量。 | doc<br><sub>—</sub> | — |  |
| `dynamic_position.py` | 组合层动态仓位回测（P2-6）—— 把「固定仓位上限」改为「随市场状态动态调整」。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `excess_model.py` | 每日 1 只 · T+3 相对上证超额：规则 c_all3 vs Ridge vs LightGBM，滚动样本外。 | code<br><sub>scripts/backtest_report.py、scripts/capacity_study.py</sub> | — | ✓ |
| `factor_ic.py` | 因子 IC / IR 体检：扩充因子库后，逐个看谁真有横截面预测力。 | code<br><sub>scripts/org_status.py</sub> | — |  |
| `fetch_fina_ext.py` | 拉取财务质量与业绩预告因子（按公告日 PIT），供 PIT 池模型使用。 | code<br><sub>research/institutional/institutional_model.py</sub> | — |  |
| `fetch_margin.py` | 拉取融资融券明细（按日批量），供「去杠杆/爆仓风险」因子验证。 | code、doc<br><sub>scripts/backtest_plan_portfolio.py</sub> | — |  |
| `fetch_stk_factor.py` | 拉取 Tushare `stk_factor_pro` 技术因子（按日全市场，只保留候选股）。 | code<br><sub>research/institutional/institutional_model.py</sub> | — |  |
| `harvest_ths_labels.py` | 拉取同花顺全量标签成分（1579 个有区分度的指数），供回测 universe 使用。 | code<br><sub>scripts/backtest_portfolio.py</sub> | — |  |
| `hot_picks.py` | 补充观察池：从「未进题材池的强势概念」里筛出**符合低吸条件**的票。 | code<br><sub>scripts/daily_panorama.py</sub> | — |  |
| `hot_themes.py` | 概念指数强度扫描 —— 补上「题材池漏掉普涨型赛道」的盲区。 | code<br><sub>scripts/daily_panorama.py、scripts/hot_picks.py</sub> | — |  |
| `live_today.py` | 盘中实盘操作建议：用实时快照评估「昨天选出的候选池」今天该怎么做。 | code、doc<br><sub>scripts/build_audit_report.py、scripts/build_expert_advice_r5_report.py</sub> | data/live | ✓ |
| `measure_label_horizon_snr.py` | 标签期限信噪比剖面（只读研究工具，不参与选股链路）。 | code<br><sub>scripts/build_horizon_study_report.py、scripts/selftest.py</sub> | — | ✓ |
| `member_audit.py` | 成分股口径审计（P0-A / P0-B，2026-10-01）—— 把「前视偏差」从标注变成量级。 | code、doc<br><sub>scripts/gen_scripts_index.py、scripts/overfit_test.py</sub> | — | ✓ |
| `model_zoo.py` | 机构式多模型集成：GBDT 家族 + 线性 + Bagging，横截面 rank 平均。 | code<br><sub>scripts/ensemble_stability.py</sub> | — |  |
| `news_discovery_metrics.py` | P2-2 消息驱动的**题材发现**指标（信息类，**不参与选股排序**）。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news | ✓ |
| `nowcast_intraday.py` | 盘中梯队预览（nowcast）—— 用实时行情推算「此刻」的涨停板与连板高度（2026-10-13 新增）。 | code、doc<br><sub>scripts/selftest.py</sub> | data/live | ✓ |
| `optimize_buy_zone.py` | 买区几何寻优（2026-10-01）。 | code、doc<br><sub>scripts/backtest_plan_portfolio.py、scripts/build_buy_zone_report.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `optimize_main_path.py` | 主路径网格寻优 —— 在「收益率优先、胜率做门槛」口径下找出最优方案。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest | ✓ |
| `overfit_test.py` | 过拟合检验（P0-C，2026-10-01）—— 回答「96 组网格选出的冠军是不是运气」。 | code、doc<br><sub>scripts/gen_scripts_index.py、scripts/selftest.py</sub> | — | ✓ |
| `oversold_bounce.py` | 超跌反弹信号（独立策略，T+1 卖出）—— 与「题材低吸」完全分离。 | code<br><sub>scripts/daily_panorama.py、scripts/selftest.py</sub> | — | ✓ |
| `pit_members.py` | 可回补的 PIT 行业成分（申万 index_member 的 in_date / out_date）。 | code<br><sub>scripts/pit_lookahead.py、scripts/selftest.py</sub> | — | ✓ |
| `portfolio_opt.py` | 组合层优化实验：每日 N 只等权 + 指数高波动闸门。 | code<br><sub>scripts/capacity_study.py、scripts/ensemble_stability.py</sub> | — |  |
| `prune_cache.py` | 回测缓存体检 / 清理 —— `data/backtest/cache/` 的体积治理入口。 | code、doc<br><sub>scripts/build_audit_round3_report.py、scripts/build_expert_advice_r6_report.py</sub> | — | ✓ |
| `settle_pick.py` | 把 `engine.pick` 的推荐结算进**独立台账**（与 playbook 台账分开）。 | code<br><sub>scripts/daily_panorama.py</sub> | — |  |
| `short_optimize.py` | 短打优化实验：题材强度/新鲜度/个股短线形态 + 出场规则（开盘价买入）。 | code<br><sub>research/institutional/institutional_model.py、scripts/excess_model.py</sub> | — |  |
| `stop_stress.py` | 止损压力测试 —— 算持有期内「最大不利偏移」(MAE) 分布，判断 6×ATR 止损是否形同虚设。 | code、doc<br><sub>scripts/selftest.py</sub> | data/backtest、data/news/backfill/ | ✓ |
| `strategy_health.py` | 策略失效监控（P1-1，README 长期遗留项）。 | code<br><sub>scripts/backtest_plan_portfolio.py、scripts/build_expert_advice_r4_report.py</sub> | — | ✓ |
| `validate_main_path_oos.py` | 主路径样本外验证 —— 96 组合网格第一名，是真的稳，还是过拟合？ | code、doc<br><sub>scripts/selftest.py、tests/test_short_horizon.py</sub> | data/backtest | ✓ |
| `zone_parity.py` | 买区参数化**等价性**校验（2026-10-01）。 | code、doc<br><sub>scripts/build_buy_zone_report.py、scripts/selftest.py</sub> | data/backtest | ✓ |

## C 档 · 疑似孤儿（32 个）

全库无引用 —— **唯一「可考虑归档」的一档**，归档前仍须查引用

| 脚本 | 一句话用途 | 引用来源 | 落盘 | 自检 |
|:--|:--|:--|:--|:--|
| `audit_fundamental_filter.py` | 四条件对回测交易的**事后归因**（2026-11-03，含 PE 三年分位）。 | —<br><sub>—</sub> | — |  |
| `backfill_limit_detail.py` | 补全涨停明细历史（20240102 起）：`limit_list_d` 全字段逐日落地。 | —<br><sub>—</sub> | — |  |
| `backtest_tops.py` | 首选池 / 非首选 / 挂单池∩首选 的对照回测。 | —<br><sub>—</sub> | — |  |
| `build_intraday_features.py` | 从 1 分钟线提取「每日日内特征」表（边拉边降维，不保留原始分钟数据）。 | —<br><sub>—</sub> | — |  |
| `capacity_study.py` | 容量与成本敏感性：这套策略能装多少钱、滑点翻倍后还剩多少。 | —<br><sub>—</sub> | — |  |
| `deep_alpha.py` | AlphaNet 风格序列深度模型 —— 替代 LightGBM 的对照实验。 | —<br><sub>—</sub> | — |  |
| `deep_alpha158.py` | AlphaNet 式残差 MLP 模型（162 因子输入）—— 深挖版。 | —<br><sub>—</sub> | — |  |
| `dl_nextday.py` | 次日选股模型（滚动训练 + 每日 top1 + 次日回填）—— 支撑「每 24 小时一版最优」。 | —<br><sub>—</sub> | — |  |
| `ensemble_stability.py` | Ridge+HGB 双模型集成的种子稳健性检验。 | —<br><sub>—</sub> | — |  |
| `extend_history.py` | 扩独立样本：并行重建更长的全市场行情与涨停缓存。 | —<br><sub>—</sub> | — |  |
| `factor_ablation.py` | 因子分组消融：13 维基础上逐组加入，找出「降回撤」与「拖累收益」的来源。 | —<br><sub>—</sub> | — |  |
| `factor_pair_scan.py` | 双因子交互扫描：在**可成交域内**检验「融资余额 × 筹码」等组合是否有条件效应。 | —<br><sub>—</sub> | — |  |
| `fast_sweep.py` | 高速批量回测（一次加载 + 一次建计划，批量评估）—— 用于大规模参数扫描。 | —<br><sub>—</sub> | — |  |
| `fetch_alt_flow.py` | 拉取非量价数据：个股资金流(moneyflow) / 龙虎榜(top_list) / 大宗交易(block_trade)。 | —<br><sub>—</sub> | — |  |
| `fetch_events.py` | 拉取财报事件：业绩预告(forecast) / 业绩快报(express)。 | —<br><sub>—</sub> | — |  |
| `health_equity_ridge.py` | 「每日 1 只 + 次日开盘买 + T+3 收盘卖」净值序列（持仓槽位 + 现金账户）。 | —<br><sub>—</sub> | — |  |
| `holding_period.py` | 持有期扫描：同一批 Ridge Top1 信号，只改退出时间。 | —<br><sub>—</sub> | — |  |
| `llm_factor_miner.py` | LLM 驱动的因子挖掘：由模型（LLM）提出公式，程序严格检验。 | —<br><sub>—</sub> | — |  |
| `llm_pick_compare.py` | 三方同口径对比：c_all3 / 直接 LLM / 上证指数（T+1 开盘买、T+3 开盘卖）。 | —<br><sub>—</sub> | — |  |
| `nextday_pick.py` | 次日收益选股：T 日收盘出信号 → T+1 开盘买入 → T+2 开盘卖出（T+1 制度约束）。 | —<br><sub>—</sub> | — |  |
| `pit_lookahead.py` | 严格同池对照：只把「成分时点」从当前快照换成 PIT，量化前视值多少收益。 | —<br><sub>—</sub> | — |  |
| `portfolio_h.py` | 把「每日 1 个信号 + 持有 H 天」按**真实组合**口径重算（资金分 H 份）。 | —<br><sub>—</sub> | — |  |
| `rank_ability.py` | 测「挂单池内的排序能力」—— 排第 1 的票，真的比排第 4 的票更好吗？ | —<br><sub>—</sub> | — |  |
| `rank_adaptive.py` | 排序键的「在线自适应」检验 —— 用已实现的历史收益动态挑排序键（bandit 思路）。 | —<br><sub>—</sub> | — |  |
| `rank_mfe_study.py` | 在**现有策略的推荐名单内**做排序研究：哪些特征能识别「推荐后 1–5 天就会拉升」的票。 | —<br><sub>—</sub> | — |  |
| `regime_test.py` | 按「环境档位」分组，看不同市场环境下的实际收益 —— 择时是否比选股更有效。 | —<br><sub>—</sub> | — |  |
| `research_loop.py` | 持续研究循环：按优先级采样配置 → 回测 → 记录 → 与线上基准比较。 | —<br><sub>—</sub> | — |  |
| `score_gate.py` | 预测超额阈值闸门：只在模型有正期望时出手。 | —<br><sub>—</sub> | — |  |
| `shape_scan_domain.py` | 在**可成交域内**系统扫描 K 线/量价形态，IS/OOS 双窗口筛选。 | —<br><sub>—</sub> | — |  |
| `short_hold_eval.py` | 兼容入口：短打评估唯一实现已迁到 `scripts/short_optimize.py`。 | —<br><sub>—</sub> | — |  |
| `test_gap_fillrate.py` | 测「外盘大涨日 → 低吸单成交率」。 | —<br><sub>—</sub> | — |  |
| `vol20_pullup_study.py` | 波动率分组：推荐后 1–5 天内「拉升」概率。 | —<br><sub>—</sub> | — |  |

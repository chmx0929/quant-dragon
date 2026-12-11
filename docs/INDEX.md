# 文档地图（INDEX）

> 本地从 2026-12-08 收盘信号起采用 **`p01_net`（扩展网格全期收益冠军 P01）**；`train_net`（训练期冠军）仅作历史对照。参数与账本见 [STATUS.md](STATUS.md)。历史文档在 `../archive/legacy_20261206/`，不可引用其中数字。

> 说明：研究/审计文档中的 `../reports/...` 链接是**本地运行产物**（`reports/` 不入库），clone 后不存在；这些链接只表示“结果可在本地复算”，不是可点击的仓库文件。现行口径以 [STATUS.md](STATUS.md) 为准。

| 文档 | 内容 |
|---|---|
| [../README.md](../README.md) | 唯一对外说明：数据口径、四层买卖点表、基准、参数验证、已知局限 |
| [PROJECTS.md](PROJECTS.md) | 四大项目隔离边界、共享资源、调度/页签映射 |
| [STATUS.md](STATUS.md) | 当前状态速查（基准/方案/数据/调度/风险） |
| [AUDIT_FULL_20261208.md](AUDIT_FULL_20261208.md) | P01 上线后全项目扫描审计（当时 2 个任务；2026-12-10 新增 H01 14:46 后为 3 个，见页首） |
| [V7_RETURN_CHAMPION_DECISION_20261207.md](V7_RETURN_CHAMPION_DECISION_20261207.md) | 全期收益冠军 P01 的四指标、历史成员、真实竞价核验与上线决定 |
| [P01_KILL_SWITCH.md](P01_KILL_SWITCH.md) | P01 停机/复审规则（30% 日净回撤告警、40% 自动停 + 人工复审；毛口径笔级评估）。**2026-12-09 已落地**：`engine/v7_kill_switch.py` + 推送置顶 + L1 停新仓 |
| [P0_EXECUTION_20261209.md](P0_EXECUTION_20261209.md) | P0 四项执行实测（含下沉前诊断）：`max_hold=3` 断崖、kill-switch、doctor 差异；P0-2/P0-3 后续已完成 |
| [OPTIMIZATION_20261209.md](OPTIMIZATION_20261209.md) | 五项优化实施汇总：卖点日历、信号级存活面板（存活组 ≡ `max_hold` 组 73/73）、买入执行价重测（**结论反转，限价 −15.08%**）、六规则下沉（逐笔全等）、研究治理 |
| [../research/theme_intraday/README.md](../research/theme_intraday/README.md) | 盘中主题交易框架（独立研究；来去由心视频提炼；不接入P01） |
| [RESEARCH_GOVERNANCE.md](RESEARCH_GOVERNANCE.md) | 研究治理：2027 起封存为验证集、实验预算与预注册、R1~R4 硬规则、已发生违例清单 |
| [EXPERT_REVIEW_20261209.md](EXPERT_REVIEW_20261209.md) | 全项目扫描的专家审查：收益结构归因（`max_hold` 是唯一正期望出口）+ 四条 P0 建议 |
| [EXPERT_REVIEW_20261209_B.md](EXPERT_REVIEW_20261209_B.md) | 专家审查 B：D2 分叉、止盈有害、换手率建议撤回、市值候选与执行端证据 |
| [DECISION_MVMIN_20261209.md](DECISION_MVMIN_20261209.md) | 决策记录：市值下限 ≥50 亿实测否决（净收益 32.7%、回撤恶化 12.10pp） |
| [FACTOR_AMV_20261208.md](FACTOR_AMV_20261208.md) | 0AMV 代理对 P01 买卖点的增量归因 + 市场门子集全路径回放（双门最优、0AMV 不加入） |
| [FACTOR_CALENDAR_20261208.md](FACTOR_CALENDAR_20261208.md) | 星期/节前节后/月末效应测试（无稳健日历过滤，不加入） |
| [AUDIT_P01_20261208_2030.md](AUDIT_P01_20261208_2030.md) | P01 上线后复核：配置/pick 确为 P01；156 笔可复现；PIT 仅 +33.46%，非前向预期 |
| [FACTOR_RELAX_SECTOR_CONCEPT_20261208.md](FACTOR_RELAX_SECTOR_CONCEPT_20261208.md) | 放宽/关闭板块与概念约束的全路径效果（均显著变差，不采用） |
| [FACTOR_HOT_LADDER_20261209.md](FACTOR_HOT_LADDER_20261209.md) | 用连板梯队/断板反包的热门板块与概念替代现行门（全部转负，不采用） |
| [FACTOR_DOMINANT_2BOARD_20261209.md](FACTOR_DOMINANT_2BOARD_20261209.md) | 用 2 连板股票出现最多的板块/概念作主线门（概念负、行业弱，不采用） |
| [FACTOR_DRAGON_TIGER_20261209.md](FACTOR_DRAGON_TIGER_20261209.md) | 龙虎榜主题/股票池选股，并按涨幅/跌幅上榜原因拆分（均不及现行 P01，不采用） |
| [STRATEGY_HUIMAQIANG_LIVE_SOP.md](STRATEGY_HUIMAQIANG_LIVE_SOP.md) | H01 尾盘回马枪实盘/纸面操作 SOP：首板筛选、T+2~T+5回调确认、14:50买入、卖出与风控 |
| [STRATEGY_HUIMAQIANG_V1.md](STRATEGY_HUIMAQIANG_V1.md) | H01 尾盘回马枪独立策略：规则、14:50执行、单仓42笔/+312.66%/回撤13.64%初筛（不并入P01） |
| [WEIBO_KOL_RADAR_V1.md](WEIBO_KOL_RADAR_V1.md) | 微博财经博主雷达：100位博主/10252帖/个人博主T+1扣成本+0.86%；无稳定每日共识；不接P01 |
| [P01_ORTHOGONAL_IDEAS_20261210.md](P01_ORTHOGONAL_IDEAS_20261210.md) | P01正交增量方向扫描：13018篇语料→首板晋级率候选；交易级改善，未全路径/不采用 |
| [EXTERNAL_RULES_VALIDATION_20261210.md](EXTERNAL_RULES_VALIDATION_20261210.md) | 外部规则全路径验证：MA60/尾盘30/竞价九形态；均未通过，P01未改 |
| [CROSS_PLATFORM_RADAR_V1.md](CROSS_PLATFORM_RADAR_V1.md) | 跨平台经验雷达 CROSS-RADAR-v1：B站/知乎/微博/贴吧采集、弱转强验证、可靠性分级（13018篇；无P01增量） |
| [ZHIHU_DISTILL_V1.md](ZHIHU_DISTILL_V1.md) | 知乎经验蒸馏 ZH-DISTILL-v1：34条高相关长文、涨停回马枪尾盘策略初筛（不接入P01） |
| [EXPERT_REVIEW_20261210.md](EXPERT_REVIEW_20261210.md) | 2026-12-10 专家扫描 C：运行态/一致性增量与 P0 建议（含 H01 14:46/口径列收口） |
| [../docs/BILI_UP_3706966528494365_20261210.md](BILI_UP_3706966528494365_20261210.md) | 向阳阳阳阳单视频ASR：科技诱多/红利银行白酒；不构成建议 |
| [../research/contest/bili_2026/FINAL_RESULT.md](../research/contest/bili_2026/FINAL_RESULT.md) | BiliDistill v1：326视频/47充电/325条转写；UP A标题策略为负，无策略打赢P01 |
| [../research/contest/bili_2026/STRATEGY_METHOD_V1.md](../research/contest/bili_2026/STRATEGY_METHOD_V1.md) | 向阳阳阳阳方法论落地BiliMethod v1：日线183笔/-26.39%/MDD-84.34% |
| [../research/contest/bili_2026/MINUTE_TEST_RESULT.md](../research/contest/bili_2026/MINUTE_TEST_RESULT.md) | 分钟K线版：14:50尾盘确认；512笔/胜率14.6%/累计-100% |
| [../research/contest/bili_2026/METHOD_LAYERS.md](../research/contest/bili_2026/METHOD_LAYERS.md) | 大盘/板块ETF/个股/仓位四层方法论与P01候选 |
| [../research/contest/bili_2026/P01_OPTIMIZATION.md](../research/contest/bili_2026/P01_OPTIMIZATION.md) | P01优化四项全路径：全部跑输，不采用 |
| [../research/contest/bili_2026/SIMILAR_UP_SCAN.md](../research/contest/bili_2026/SIMILAR_UP_SCAN.md) | 类似UP扫描：306作者/406视频，15候选/45ASR，ETF轮动近似失败 |
| [PIT_IMPACT_20261211.md](PIT_IMPACT_20261211.md) | P01前视影响：研究上界+8221.63% vs 严格PIT+33.46%；生产已PIT |
| [PIT_ARCHIVE_SOP.md](PIT_ARCHIVE_SOP.md) | PIT归档与验证SOP：行业1481日、ETF/概念从2026-12-06逐日、每日校验 |
| [UP_RADAR_V1.md](UP_RADAR_V1.md) | B站炒股UP策略雷达：299位UP初筛、25位候选、验证优先级与硬性准入 |
| [QL_DISTILL_V1.md](QL_DISTILL_V1.md) | 擒龙先生 260条视频/252条字幕经验蒸馏、标题市场状态指数初筛与 QL-DISTILL-v1 观察版（不进入生产） |
| [UP_DISTILL_V1.md](UP_DISTILL_V1.md) | UP主「陈小群o」112条视频经验蒸馏、可编码规则初筛与 UP-DISTILL-v1 观察版（不进入生产） |
| [FACTOR_SEAL_TIME_20261209.md](FACTOR_SEAL_TIME_20261209.md) | 涨停封板时间/强度过滤与强封延后卖出评估（全路径均不采用） |
| [STRATEGY_LIBRARY.md](STRATEGY_LIBRARY.md) | 实验策略清单（脚本生成；飞书「策略实验清单」同源，✅=现行应用） |
| [FACTORIAL_BUY_SELL_20261207.md](FACTORIAL_BUY_SELL_20261207.md) | 买点与卖点联合网格、49,746,960,000 个参数组合及样本选择方法 |
| [FACTORIAL_PROJECT_REVIEW_20261207.md](FACTORIAL_PROJECT_REVIEW_20261207.md) | 现有买卖点研究与代码路径的总览审查 |
| [V7_PIT_MEMBERSHIP_20261207.md](V7_PIT_MEMBERSHIP_20261207.md) | 细行业/行业ETF代理/概念成员的历史 PIT 证据 |
| [V7_FIXED_ENTRY_RISK_20261207.md](V7_FIXED_ENTRY_RISK_20261207.md) | 固定买点后的卖点与持仓风控网格 |
| [V7_AUCTION_EXECUTION_SELECTION_20261207.md](V7_AUCTION_EXECUTION_SELECTION_20261207.md) | 真实集合竞价容量与成交可行性检验 |
| [V7_STRATEGY.md](V7_STRATEGY.md) | 规则 + 参数证据 + 已否决方向 + 空仓资金 + 已知局限 |
| [V7_SECTOR_COMPARISON_20261206.md](V7_SECTOR_COMPARISON_20261206.md) | 历史 131 笔基准的六组行业分类、成分时点及 ETF 代理对照 |
| [V7_PARAMETER_FRONTIER_20261206.md](V7_PARAMETER_FRONTIER_20261206.md) | **历史口径**：66,825 组 train_net 全样本比较（非现行 P01） |
| [V7_PLAYBOOK.md](V7_PLAYBOOK.md) | 实盘操作手册（买/卖/异常处理） |
| [LESSONS_20261206.md](LESSONS_20261206.md) | **优化经验与踩坑清单**（39 条，优先读） |
| [AUDIT_FULL_20261206.md](AUDIT_FULL_20261206.md) | **前代口径全项目审查**：结构图、P1×8 修复、文档更正、买卖点改进 S1~S8 与优先级 |
| [AUDIT_FULL_20261207.md](AUDIT_FULL_20261207.md) | **新口径独立审查**：模块/函数/数据流、B1~C1 修复、`full_net` vs 旧参数的同引擎对比，以及 `train_net` 落地依据 |
| [PARAM_S1S5_20261206.md](PARAM_S1S5_20261206.md) | **买卖点改进执行结果**：S4 六条卖点边际贡献、S1/S5 否决数据、S6 可成交性提示、S2 前置检验 |
| [CODE_AUDIT_20261206.md](CODE_AUDIT_20261206.md) | **代码/文档审计（2026-12-06）**：bug 清单+优先级、待决策隐患、项目与买卖点改进建议 |
| [BACKTEST_DETAIL.md](BACKTEST_DETAIL.md) | 逐笔回测明细（脚本生成） |
| [DATA_MANIFEST.md](DATA_MANIFEST.md) | 数据资产清单（脚本生成） |
| [PARAM_OPT_20261206.md](PARAM_OPT_20261206.md) | 参数寻优记录（历史文档：早期口径，判定纪律仍有效） |
| [V7_MA_ABLATION_20261207.md](V7_MA_ABLATION_20261207.md) | 个股和板块均线排列、原有买卖点删减、单仓联合回放与按年验证 |
| [AUDIT_BUYSELL_20261206.md](AUDIT_BUYSELL_20261206.md) | 买卖点专项审计（历史文档：早期口径，问题清单仍有效） |
| [STRATEGY_AUDIT_20261206.md](STRATEGY_AUDIT_20261206.md) | 全项目审计（历史文档：P0-1 账本泄漏等） |
| [CHANGELOG.md](CHANGELOG.md) | 全部变更与实验流水（按编号及基准代次） |
| ../reports/README.md（本地 reports/README.md，不入库） | 实验产物目录说明（现行交易、净值及行业对照的产物位置） |
| ../archive/legacy_20261206/ | 旧内核（topdown_v1~v10）、52 份 v7 前历史文档、旧 README、AGENT_ORG |

> 现行唯一内核：`research/rebuild/topdown_v9.py`；唯一参数源：`config/v7.py`；
> 买点规则单一实现：`pick_v7.py`；卖点规则单一实现：`engine/v7_exit.py`；
> 层表单一来源：`engine/v7_layers.py`（`gen_strategy_tables --check` 校验）。

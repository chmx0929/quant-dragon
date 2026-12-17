# 文档地图

先读 [AGENTS.md](../AGENTS.md) 和 [状态](STATUS.md)。2026-12-17 收盘起，A21337 使用同群限价单仓。P01 及旧版 A21337 保留原始记录，见 [P01 归档](../archive/p01_peer_12_4_19_20261216/README.md)和 [v1 历史规则](A21337_V1_ARCHIVE.md)。

`reports/` 和部分数据仅在本机保留。文中引用的实验产物可能无法从干净检出直接读取。按日期命名的报告保留当时的口径，“当前”和“实盘”均指原日期。更新说明以明确标注的复核日期为准。

## 业务入口

| 位置 | 阅读范围 |
|---|---|
| [限价版复核](A21337_VALIDATION.md) · [交互回放](A21337_REVIEW.html) · [可复现实验](../research/a21337/validation/README.md) | 年度收益、收盘和盘中回撤、历史执行问题、模型否决与数据局限 |
| [生产验收](A21337_PRODUCTION.md) | 生效时点、数据来源、风险复核、历史对账及已知局限 |
| [旧同群联合寻优](A21337_PEER_SEARCH.md) · [复现](../research/a21337/README.md) · [早期原型](A21337_PEER_VALIDATION.md) | 同群成员、命名互证、样本内寻优与逐年重选 |
| [完整策略](A21337_STRATEGY.md) · [命令](A21337_HARNESS.md) · [飞书](A21337_FEISHU.md) | 双分支、晨核、日内穿价、持仓、退出及年度页签 |
| [线上系统](../online/README.md) | A21337 限价模型与 P01 归档的隔离边界 |
| [策略研究](../research/README.md) | 候选目录、研究边界与 2026-12-16 漏斗回测 |
| [结项经验](../research/LESSONS.md) | 否决、仅追踪、已移除脚本和复查条件 |
| [回放入口](../dashboard.html) · [历史看板与重建](../research/dashboard/README.md) | A21337 限价版与历史项目分开查看。历史登记和 P01 持仓仅供追溯 |

## 公共设施

| 文档 | 阅读范围 |
|---|---|
| [项目入口](../AGENTS.md) | 按问题定位配置、实现和当日凭证，明确写入及推送边界 |
| [WorkBuddy 工作记忆](../.workbuddy/memory/MEMORY.md) | 本地协作约定，旧记忆仅供追溯 |
| [脚本索引](../scripts/README.md) | 运行与研究入口、生成来源 |
| [QuantBox](../dsh-plugin-v2/README.md) | 本地面板、独立筛选器、实验选股与回测 |
| [../README.md](../README.md) | 项目总览、数据口径、规则层表与冻结研究 |
| [PROJECTS.md](PROJECTS.md) | A21337 新表、P01 归档表、三张研究表、共享资源与隔离边界 |
| [STATUS.md](STATUS.md) | 当前状态速查（基准/方案/数据/调度/风险） |
| [ARTIFACTS.md](ARTIFACTS.md) | 研究/验证产物的用途、线上独立性、保留边界与清理记录 |
| [DATA_MANIFEST.md](DATA_MANIFEST.md) | 数据资产清单（脚本生成） |

## P01 归档

> 当前选股入口见 [A21337](../online/README.md)。以下 P01 规则和任务文档只作历史依据，不得据此执行旧任务。

| 文档 | 阅读范围 |
|---|---|
| [P01_ROLES_RELEASE.md](P01_ROLES_RELEASE.md) | 历史：本地验收、用户交接指令、外部任务与飞书核对顺序 |
| [P01_ROLES_HARNESS.md](P01_ROLES_HARNESS.md) | 两项任务的完整正文、运行边界和异常处理 |
| [P01_KILL_SWITCH.md](P01_KILL_SWITCH.md) | 账户净值最大回撤触发 L0 告警或 L1 停新仓，L2 按完整平仓的净收益与近期回撤提示复审 |
| [PIT_IMPACT_20261211.md](PIT_IMPACT_20261211.md) | P01 同期回放，冻结事后成分 +8221.63%，按可见成分重放 +33.46%，均为样本内 |
| [PIT_ARCHIVE_SOP.md](PIT_ARCHIVE_SOP.md) | 行业、行业 ETF 及概念的可见日期、归档和缺口处理 |
| [V7_STRATEGY.md](V7_STRATEGY.md) | P01 生效条件、买卖规则、窗口定义、排序和适用范围 |
| [V7_PLAYBOOK.md](V7_PLAYBOOK.md) | 实盘操作手册（买/卖/异常处理） |

## 策略研究

| 文档 | 阅读范围 |
|---|---|
| [概念角色](../research/concept_roles/README.md) | 合并核心票日线和盘中成分复核，保留原指纹和独立收益单位 |
| [多角色与独立选股](../research/concept_roles/rotation/README.md) | 两套按收盘确认的历史库、同轮兼任、名单匹配、低位和持有期、失败判定 |
| [P01 候选、买点和卖点联合研究](../research/p01/roles/README.md) | 核心优先、同群替代、龙头封板、弹性与小弟、成交和风险。[保留 P01 原价格条件与逐项贡献](../research/p01/roles/EFFECTS.md) · [买前避弱、强群优先与固定入场对照](../research/p01/roles/FILTERS.md) · [复算](../research/p01/roles/REPLAY.md) |
| [P01 历史复核](../research/p01/README.md) | 对照信号涨幅上限，复查单项归因与成交敏感性 |
| [323 个业务概念与 P01 对照](../research/p01/business_grid/RESULTS.md) | [阶段看板](../artifacts/p01_business_replacement_20261215/stage/index.html)比较零费用、同风险池的四套方案。[暂停记录](../research/p01/business_grid/PAUSED.md)区分已完成和待核验部分 |
| [盘中每10分钟扫描回测](../research/p01/INTRADAY_SCAN_FUNNEL.md) | 每日收盘选候选、次日9:40起每10分钟首次触发买入；全扫描+125.7%/18.3%，弱于10:00确认+209.3%/18.0%；9:40-9:50占57% |
| [保留多头+趋势向上回测](../research/p01/TREND_UP_FUNNEL_BACKTEST.md) | 只加ETF MA7向上N=1.5 T+3 +226.0%/18.0%（基准+179.3%/23.1%）；个股+ETF都加上行+26.3%/42.0%变差；期货未测 |
| [筹码分布替代多头回测](../research/p01/CHIP_FUNNEL_BACKTEST.md) | 个股筹码可得；ETF/期货无自身筹码，板块用成分聚合；最好筹码变体+162.6%/31.8%仍低于基准+179.3%/23.1%；未改善 |
| [T-1收盘漏斗回测](../research/p01/TEN_AM_PREV_CLOSE.md) | 全部条件前移T-1收盘、T开盘买；整体弱于10:00版；N=1.5 T+3无门-9.5%/加门+18.0%；N=1.8加门+89.8%/26.3%但年度集中 |
| [10:00 漏斗回测 · 加前日涨停≥50](../research/p01/TEN_AM_FUNNEL_LIMIT50.md) | 同口径加T-1涨停≥50：信号5054；N=1.5 T+3收盘 +112.3%/回撤21.7%，低于未加门+176.7%/23.1%；2024好、2025-2026差 |
| [10:00 漏斗回测](../research/p01/TEN_AM_FUNNEL_BACKTEST.md) | 2024–2026；五层漏斗+10:00买入+1/2/3日开盘/收盘；按市值与N分层；零费用；无期货、ETF非AUM |
| [P01业务相关弹性票与回测](../research/p01/BUSINESS_ELASTIC_250.md) | 346业务概念的弹性票/区间图；业务相关硬门槛回测、变差诊断、3888组全维度寻参均未提升、未接入；非PIT [回测](../research/p01/BUSINESS_388_BACKTEST.md) · [诊断](../research/p01/BUSINESS_388_BACKTEST_DIAGNOSIS.md) · [寻参](../research/p01/BUSINESS_388_GRID.md) |
| [P01 时点与资金复核](P01_TIMING.md) | 默认回放、同开盘换仓对照、截断验证、整手与滑点、剩余偏差 |
| [主观想法验证工具](../research/subjective/README.md) | 手工信号、条件配置、委托与回测结果 |
| [核心票研究结论](../research/subjective/CORE_RESULTS.md) | 事前冻结与全期回看、跨年度对照、失败结论及限制 |
| [核心票方法与复现](../research/subjective/CORE_METHOD.md) | 角色重叠、成分时点、组合参数、交易顺序、数据检查和离线查询 |
| [核心票试验协议](../research/subjective/CORE_PROTOCOL.md) | 第 5 项开发、筛选、冻结与复核标准 |
| [Codex 自主策略归档](../research/discovery/README.md) | D01、D02 已否决的规则、开发与复核、复现命令 |
| [上轮优化对照](OPTIMIZATION_20261212.md) | 三项预注册结论、四方向复现命令和样本限制，未切换生效档案 |
| [四方向审计与复现](../overview.md) | 2026-12-12 的信号时点、成交、风险、优化试验与清理记录 |
| [RESEARCH_GOVERNANCE.md](RESEARCH_GOVERNANCE.md) | 研究治理：2027 起封存为验证集、实验预算与预注册、R1~R4 硬规则、已发生违例清单 |
| [STRATEGY_LIBRARY.md](STRATEGY_LIBRARY.md) | 实验策略清单（脚本生成；飞书「策略实验清单」同源，✅=现行应用） |
| [BACKTEST_DETAIL.md](BACKTEST_DETAIL.md) | 冻结研究的 156 笔回测明细（脚本生成，含事后成分） |

### 盘中证据、博主追踪与回马枪留档

| 文档 | 阅读范围 |
|---|---|
| [回踩与分时均价](../research/theme_intraday/OPTIMIZATION_VWAP.md) | 价格相关性代理、已观测与静态回填三组分开统计 |
| [微博入场时间](../research/blogger/README.md) | 旧语料开盘限价与延时确认的探索方法，单独补齐价格边界 |
| [回马枪缩量区间](../research/huimaqiang/VOLUME_BAND_20261212.md) | 单仓扣费、持仓顺延、成交限制和压力检验 |
| [../research/theme_intraday/README.md](../research/theme_intraday/README.md) | 概念角色的盘中成员与成交对照，参见[分钟回放 V7](../research/theme_intraday/BACKTEST_V7.md) |
| [STRATEGY_HUIMAQIANG_LIVE_SOP.md](STRATEGY_HUIMAQIANG_LIVE_SOP.md) | H01 纸面操作 SOP，14:46 启动，14:50 取快照 |
| [STRATEGY_HUIMAQIANG_V1.md](STRATEGY_HUIMAQIANG_V1.md) | H01 回马枪按下一分钟撮合，单仓 13 笔，累计 −37.85%，旧结果停用 |
| [WEIBO_KOL_RADAR_V1.md](WEIBO_KOL_RADAR_V1.md) | 微博盘中追踪与日终台账，旧文字样本的 MA20 分段试验 |
| [CROSS_PLATFORM_RADAR_V1.md](CROSS_PLATFORM_RADAR_V1.md) | 跨平台经验雷达 CROSS-RADAR-v1：B站/知乎/微博/贴吧采集、弱转强验证、可靠性分级（13018篇；无P01增量） |
| [ZHIHU_DISTILL_V1.md](ZHIHU_DISTILL_V1.md) | 知乎经验蒸馏 ZH-DISTILL-v1：34条高相关长文、涨停回马枪尾盘策略初筛（不接入P01） |
| [../distillation/reports/legacy/BILI_UP_3706966528494365_20261210.md](../distillation/reports/legacy/BILI_UP_3706966528494365_20261210.md) | 向阳阳阳阳单视频ASR：科技诱多/红利银行白酒；不构成建议 |
| [../research/contest/bili_2026/FINAL_RESULT.md](../research/contest/bili_2026/FINAL_RESULT.md) | B 站标题代理研究，51 笔，胜率 39.2%，累计 −9.07%。与微博追踪分开 |
| [../research/contest/bili_2026/STRATEGY_METHOD_V1.md](../research/contest/bili_2026/STRATEGY_METHOD_V1.md) | BiliMethod 日线近似，183 笔，历史股票资格以当前名称近似，不能视为当时已知 |
| [../research/contest/bili_2026/MINUTE_TEST_RESULT.md](../research/contest/bili_2026/MINUTE_TEST_RESULT.md) | 旧 512 笔分钟结果已撤回。提前用了收盘信息，分钟排序和复权口径也有问题 |
| [../research/contest/bili_2026/METHOD_LAYERS.md](../research/contest/bili_2026/METHOD_LAYERS.md) | 大盘、板块 ETF、个股、仓位四层研究假设，未接入 P01 |
| [../research/contest/bili_2026/P01_OPTIMIZATION.md](../research/contest/bili_2026/P01_OPTIMIZATION.md) | P01优化四项全路径：全部跑输，不采用 |
| [../research/contest/bili_2026/SIMILAR_UP_SCAN.md](../research/contest/bili_2026/SIMILAR_UP_SCAN.md) | 类似UP扫描：306作者/406视频，15候选/45ASR，ETF轮动近似失败 |
| [distillation/README.md](../distillation/README.md) | 博主研究独立目录：六位UP全量视频/文本/关键帧与多博主经验蒸馏（只读研究，不改P01） |
| [distillation/DISTILLATION_V2.md](../distillation/DISTILLATION_V2.md) | 九位UP经验蒸馏V2：D9过左峰/D10国家队/D11涨停温度；只做候选假设 |
| [distillation/DISTILLATION_V3.md](../distillation/DISTILLATION_V3.md) | 十位UP视频×行情结合：情绪/涨停/均线状态下的条件化标签与选股应用 |
| [六位UP全量视频与蒸馏](../distillation/reports/UP_VIDEO_FULL_6UP_20261214.md) | 2494条视频、2456条文本、多UP市场状态/题材/风控语料与选股候选假设 |
| [UP_RADAR_V1.md](../distillation/reports/legacy/UP_RADAR_V1.md) | B站炒股UP策略雷达：299位UP初筛、25位候选、验证优先级与硬性准入 |
| [QL_DISTILL_V1.md](../distillation/reports/legacy/QL_DISTILL_V1.md) | 擒龙先生 260条视频/252条字幕经验蒸馏、标题市场状态指数初筛与 QL-DISTILL-v1 历史观察记录（已结项） |
| [UP_DISTILL_V1.md](../distillation/reports/legacy/UP_DISTILL_V1.md) | UP主「陈小群o」112条视频经验蒸馏、可编码规则初筛与 UP-DISTILL-v1 观察版（不进入生产） |

## 历史研究和审计

| 文档 | 阅读范围 |
|---|---|
| [AUDIT_FULL_20261208.md](AUDIT_FULL_20261208.md) | 当日对 P01 的扫描，含随后修复说明。历史任务数量仅适用于原日期 |
| [V7_RETURN_CHAMPION_DECISION_20261207.md](V7_RETURN_CHAMPION_DECISION_20261207.md) | 全期收益冠军 P01 的四指标、历史成员、真实竞价核验与上线决定 |
| [P0_EXECUTION_20261209.md](P0_EXECUTION_20261209.md) | P0 四项执行实测（含下沉前诊断）：`max_hold=3` 断崖、kill-switch、doctor 差异；P0-2/P0-3 后续已完成 |
| [OPTIMIZATION_20261209.md](OPTIMIZATION_20261209.md) | 五项优化实施汇总：卖点日历、信号级存活面板（存活组 ≡ `max_hold` 组 73/73）、买入执行价重测（**结论反转，限价 −15.08%**）、六规则下沉（逐笔全等）、研究治理 |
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
| [P01_ORTHOGONAL_IDEAS_20261210.md](P01_ORTHOGONAL_IDEAS_20261210.md) | P01正交增量方向扫描：13018篇语料→首板晋级率候选；交易级改善，未全路径/不采用 |
| [EXTERNAL_RULES_VALIDATION_20261210.md](EXTERNAL_RULES_VALIDATION_20261210.md) | 外部规则全路径验证：MA60/尾盘30/竞价九形态；均未通过，P01未改 |
| [EXPERT_REVIEW_20261210.md](EXPERT_REVIEW_20261210.md) | 2026-12-10 专家扫描 C：运行态/一致性增量与 P0 建议（含 H01 14:46/口径列收口） |
| [FACTOR_SEAL_TIME_20261209.md](FACTOR_SEAL_TIME_20261209.md) | 涨停封板时间/强度过滤与强封延后卖出评估（全路径均不采用） |
| [FACTORIAL_BUY_SELL_20261207.md](FACTORIAL_BUY_SELL_20261207.md) | 买点与卖点联合网格、49,746,960,000 个参数组合及样本选择方法 |
| [FACTORIAL_PROJECT_REVIEW_20261207.md](FACTORIAL_PROJECT_REVIEW_20261207.md) | 现有买卖点研究与代码路径的总览审查 |
| [V7_PIT_MEMBERSHIP_20261207.md](V7_PIT_MEMBERSHIP_20261207.md) | 细行业/行业ETF代理/概念成员的历史 PIT 证据 |
| [V7_FIXED_ENTRY_RISK_20261207.md](V7_FIXED_ENTRY_RISK_20261207.md) | 固定买点后的卖点与持仓风控网格 |
| [V7_AUCTION_EXECUTION_SELECTION_20261207.md](V7_AUCTION_EXECUTION_SELECTION_20261207.md) | 真实集合竞价容量与成交可行性检验 |
| [V7_SECTOR_COMPARISON_20261206.md](V7_SECTOR_COMPARISON_20261206.md) | 历史 131 笔基准的六组行业分类、成分时点及 ETF 代理对照 |
| [V7_PARAMETER_FRONTIER_20261206.md](V7_PARAMETER_FRONTIER_20261206.md) | **历史口径**：66,825 组 train_net 全样本比较（非现行 P01） |
| [LESSONS_20261206.md](LESSONS_20261206.md) | 当时的优化经验与踩坑记录 |
| [AUDIT_FULL_20261206.md](AUDIT_FULL_20261206.md) | **前代口径全项目审查**：结构图、P1×8 修复、文档更正、买卖点改进 S1~S8 与优先级 |
| [AUDIT_FULL_20261207.md](AUDIT_FULL_20261207.md) | 旧版独立审查，记录 full_net 与 train_net 的比较及当时的选择依据 |
| [PARAM_S1S5_20261206.md](PARAM_S1S5_20261206.md) | **买卖点改进执行结果**：S4 六条卖点边际贡献、S1/S5 否决数据、S6 可成交性提示、S2 前置检验 |
| [CODE_AUDIT_20261206.md](CODE_AUDIT_20261206.md) | **代码/文档审计（2026-12-06）**：bug 清单+优先级、待决策隐患、项目与买卖点改进建议 |
| [PARAM_OPT_20261206.md](PARAM_OPT_20261206.md) | 参数寻优记录（历史文档：早期口径，判定纪律仍有效） |
| [V7_MA_ABLATION_20261207.md](V7_MA_ABLATION_20261207.md) | 个股和板块均线排列、原有买卖点删减、单仓联合回放与按年验证 |
| [AUDIT_BUYSELL_20261206.md](AUDIT_BUYSELL_20261206.md) | 买卖点专项审计（历史文档：早期口径，问题清单仍有效） |
| [STRATEGY_AUDIT_20261206.md](STRATEGY_AUDIT_20261206.md) | 全项目审计（历史文档：P0-1 账本泄漏等） |
| [CHANGELOG.md](CHANGELOG.md) | 变更流水，按编号保留写作时点的判断与原口径 |

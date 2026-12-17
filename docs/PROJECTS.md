# 业务入口与飞书工作簿（2026-12-17）

[项目入口](../AGENTS.md) · [当前状态](STATUS.md) · [A21337 规则](A21337_STRATEGY.md) · [A21337 生产化](A21337_PRODUCTION.md) · [文档地图](INDEX.md)

选股系统使用 A21337 同群限价单仓。P01 已归档。回马枪、博主推荐、盘中主题的研究工作簿独立维护。外部任务由用户负责；当前 A21337 两项任务的切换回读见 [STATUS](STATUS.md) 与 [HARNESS](A21337_HARNESS.md)，平台实际状态以运行记录为准。

## 1. A21337 选股

- 表格：**A21337选股**
- 链接：https://my.feishu.cn/sheets/EnCLsqYW9hzwGjtXLzAc2Hfjn5e
- 年度页签为限价计划、限价漏斗、限价晨核和限价持仓。只追加并回读本版页签，历史页签原样保留。
- 2026-12-16 旧版运行结果为空仓。新档从 2026-12-17 的空仓晨核起单独记录，不把旧版回测、模拟账户和真人交易混算。
- [写入及回读逻辑](../online/a21337/report.py)校验 A21337 工作簿标识。详见[页签说明](A21337_FEISHU.md)。

## 2. 旧 P01 表（归档只读）

- 表格：**P01选股**，链接：https://my.feishu.cn/sheets/RYZzse5orhB0YAtpFtIcg82wnRT
- 状态：P01 已归档（tag p01-peer-12-4-19-final），旧 P01 09:00/20:00 任务已停用；当前 09:00/20:00 已切为 A21337 `a21337_limit_v3`（用户维护），旧表只保留审计，不再写新计划。
- 历史规则、验收和交接见 [P01_ROLES_RELEASE](P01_ROLES_RELEASE.md)、[V7_STRATEGY](V7_STRATEGY.md)；P01 代码只作归档复核，见 [online/README](../online/README.md)。

## 3. 策略研究 · 回马枪纸面记录

- 表格：**回马枪**，链接：https://my.feishu.cn/sheets/LMGvsnjlZhrzBItTwHccdAocnIb
- 页签：回马枪信号 / 运行日志
- 原调度为 14:46 启动，14:50 纸面快照，14:51 分钟开盘价仅供模拟；扫描只写本地纸面信号，单独执行 scripts/feishu_hmq_sync.py 才写表，按行追加、不去重。
- 仅追踪/纸面记录，不接入 P01/A21337 生产计划。

## 4. 策略研究 · 博主推荐追踪

- 表格：**博主推荐**，链接：https://my.feishu.cn/sheets/CSPJsC6sKhVHs2ttZDJcvmEfnEf
- 页签：博主荐股追踪 / 博主推荐台账 / 博主胜率 / 板块追踪 / 运行日志
- 原调度为盘中每10分钟、09:29、15:00、20:30 板块追踪、20:40 台账；面向微博。B 站、知乎为独立历史研究，板块追踪用于观察市场环境。
- 仅追踪/研究，不与 P01/A21337 的每日信号混算。

## 5. 策略研究 · 盘中主题展示

- 表格：**盘中主题**，链接：https://my.feishu.cn/sheets/D0mssNBjChz8cgtdQOBcRjYQntd
- 页签：框架说明 / 视频清单 / 研究假设 / 核心票库 / 运行日志
- 原周五 20:45 任务更新[展示库](../research/theme_intraday/CORE_HISTORY.md)。只在交易日盘后、通过行情完整性检查并核对远端读回后落地正式 CSV；仅供查阅，多角色本机预览与已发布文件分离。

## 共享资源与隔离

- P01 完整历史位于 archive/p01_peer_12_4_19_20261216/ 和 [归档说明](../archive/p01_peer_12_4_19_20261216/README.md)；旧 P01 兼容命令指 online/p01/，只作归档复核。
- 回马枪纸面扫描位于 research/huimaqiang/；博主扫描与台账工具位于 research/blogger/；外部编排沿用原 scripts/ 路径。
- 共享行情与数据路径以 [DATA_MANIFEST](DATA_MANIFEST.md)、[PIT_ARCHIVE_SOP](PIT_ARCHIVE_SOP.md) 为准。各研究方向读取共享行情，不自行改写线上数据。
- scripts/feishu_projects.py 固定业务脚本到项目表；共享运行日志先看 FEISHU_PROJECT，再看任务名和脚本名。备注不参与路由。
- 每个项目只写自己的表；A21337 与 P01 写入入口分离；P01 归档后不再运行旧计划、补跑或回退。
- 离线隔离检查：python scripts/check_project_isolation.py --offline；注意该检查仍包含 P01 归档兼容层，详见 [AGENTS](../AGENTS.md)。

## 本地研究与历史资料

- [概念角色](../research/concept_roles/README.md)、[P01 改进](../research/p01/README.md) 与 [business_grid](../research/p01/business_grid/README.md) 的研究证据保留；A21337 来源与暂停清单见 [RESULTS](../research/p01/business_grid/RESULTS.md)、[PAUSED](../research/p01/business_grid/PAUSED.md)。
- [P01 改进](../research/p01/README.md) 下的 10:00 漏斗、筹码、趋势向上、T-1 收盘、盘中 10 分钟扫描等 2026-12-16 回测均不接入线上；入口见 [research/README](../research/README.md)。
- [普通 JSON 试验](../research/subjective/README.md) 与 [Codex 自主策略](../research/discovery/README.md) 不接远端/账户/交易调度。
- 历史 P01/V7 研究文档保留在 docs/INDEX 的“历史研究和审计”区；它们只代表当时口径，不是当前生产入口。

## 旧表

- 旧单表已改名：**旧版归档（已迁移停用）**；只保留“迁移说明”页，不再写入。

> 仅为量化研究参考，不构成投资建议。

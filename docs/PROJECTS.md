# 两个业务入口与四张飞书工作簿

[线上系统](../online/README.md)只运行 P01。[策略研究](../research/README.md)按假设和证据组织。下列四个名称是 2026-12-11 分表后保留的写入目标，不能据此推断有四套线上系统。旧单表已归档，调度启停状态要查外部平台。先读[项目入口](../AGENTS.md)和[当前配置](STATUS.md)。

## 1. 线上系统 · P01选股

- 表格：**P01选股**
- 链接：https://my.feishu.cn/sheets/RYZzse5orhB0YAtpFtIcg82wnRT
- 页签：每日信号 / 选股漏斗 / 持仓监控 / 策略说明 / 逐笔明细 / 前向对照 / 策略实验清单 / 运行日志 / 角色库 / 角色历史
- 2026-12-14 清理：旧 p01_net 每日信号、旧持仓历史、156笔旧回测、旧影子、旧策略说明已删除；保留当前角色回放96笔和当前策略，旧内容备份在本机。
- 调度：09:00晨间、20:00主选股
- 已切换为 `p01_peer_12_4_19`（指纹 `5fd30d26240fba23`）。仅由 `roles_sheet` 负责 P01 写表，Harness 原会话转发正文。前向对照保留原影子历史，不用旧净值代表角色方案。
- 2026-12-13 17:19 已完成 P01 工作簿 install+verify；7 项研究调度已退出，所有历史工作簿与页签保留。

## 2. 策略研究 · 回马枪纸面记录

- 表格：**回马枪**
- 链接：https://my.feishu.cn/sheets/LMGvsnjlZhrzBItTwHccdAocnIb
- 页签：回马枪信号 / 运行日志
- 原调度为 14:46 启动，14:50 纸面快照，14:51 分钟开盘价仅供模拟
- 扫描仅写本地纸面信号。单独执行 `scripts/feishu_hmq_sync.py` 才写表，按行追加，重复调用不去重。

## 3. 策略研究 · 博主推荐追踪

- 表格：**博主推荐**
- 链接：https://my.feishu.cn/sheets/CSPJsC6sKhVHs2ttZDJcvmEfnEf
- 页签：博主荐股追踪 / 博主推荐台账 / 博主胜率 / 板块追踪 / 运行日志
- 原调度为盘中每10分钟、09:29、15:00、20:30板块追踪、20:40台账
- 上述扫描面向微博。B 站、知乎为独立历史研究，板块追踪用于观察市场环境。

## 4. 策略研究 · 概念角色的盘中主题展示

- 表格：**盘中主题**
- 链接：https://my.feishu.cn/sheets/D0mssNBjChz8cgtdQOBcRjYQntd
- 页签：框架说明 / 视频清单 / 研究假设 / 核心票库 / 运行日志
- 原周五 20:45 任务用于更新[展示库](../research/theme_intraday/CORE_HISTORY.md)。只在交易日盘后、通过行情完整性检查并核对远端读回后才落地正式 CSV。仅供查阅。多角色本机预览与已发布的文件分离。

## 共享资源

同名命令与实现的对应关系见 [scripts/__init__.py](../scripts/__init__.py)。P01 位于 `online/p01/`，回马枪纸面扫描位于 `research/huimaqiang/`，博主扫描与台账工具位于 `research/blogger/`。外部编排仍使用原 `scripts/` 路径。

- 角色单仓用 `data/backtest/cache/marketx_live_raw.pkl` 和逐日因子，原前复权行情位于 `data/backtest/cache/marketx_live.pkl` 和 `data/minute`。各研究方向读取共享行情，数据维护脚本负责更新。
- `scripts/feishu_track_sheet.py`：飞书token；
- `scripts/feishu_projects.py`：业务脚本固定对应项目。共享运行日志先看 `FEISHU_PROJECT`，再看任务名和脚本名。备注不参与路由，缺失或重复的表格标识会报错；
- `scripts/feishu_runlog_sync.py`：运行日志自动路由到对应项目表；
- `config/v7.py` 定义 2 项目标调度，`config/roles_online.py` 固定单仓规则。飞书原版独立写入脚本已停写。

## 插件与实验

[QuantBox](../dsh-plugin-v2/README.md) 用 `scripts/export_panel_v7.py` 生成本地展示。`scripts/screen_v7.py` 把选股中间结果放在临时目录，按 `--output` 输出。插件 `lib/lab` 使用独立副本，选股与回测分别默认写 `reports/_lab_pick.json` 和 `reports/_lab_bt.json`，不进入主系统候选与成交记录。

## 隔离规则

1. 非P01脚本不得写P01选股/持仓/卖点产物；
2. P01不得引用微博/主题/H01模块；
3. 每个项目只写自己的表；
4. P01参数改动必须全路径验证；
5. 离线检查用 `python scripts/check_project_isolation.py --offline`，去掉 `--offline` 会读取远程页签核验。

## 本地研究和原始资料

- [概念角色](../research/concept_roles/README.md)日线的[独立选股](../research/concept_roles/rotation/README.md)和 [P01 联动](../research/p01/roles/README.md)保存在 `artifacts/role_lab_20261213/verified/`。[附加买卖点](../research/p01/roles/FILTERS.md)存于其下 `interaction/conditioned/`，只用于历史回放。早期第 5 项 [corelab](../research/subjective/CORE_METHOD.md) 在 `artifacts/subjective/`。第 5 至 7 项均未通过。盘中主题有单独展示表，不能从中回填日线历史名单。
- [P01 改进](../research/p01/README.md)与正式计划分离。回放内核或归因脚本可能写本机研究报告，不得作为生产入口。
- [普通 JSON 试验](../research/subjective/README.md)可写 `artifacts/subjective/` 或 `reports/subjective/`。[Codex 自主策略](../research/discovery/README.md)保留 D01、D02 否决结果及 `artifacts/discovery/`。这两套工具不接远端、影子账户或交易调度。
- 工作区保留原数据和输出路径。`research/selection_lab/industry_map.pkl` 是共享的静态行业映射，使用范围取决于回放模式。不得把该目录连同数据作为淘汰代码移除。

## 旧表

- 旧单表已改名：**旧版归档（已迁移停用）**
- 旧表只保留“迁移说明”页；不再写入。

> 仅为量化研究参考，不构成投资建议。

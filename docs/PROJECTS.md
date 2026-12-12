# 四项目隔离与飞书表格（2026-12-11 分表）

六个方向中四个项目各自使用独立飞书表格。旧单表已归档，仅保留迁移说明。下列时间按[仓库配置](STATUS.md)列出，外部启停状态须另查。运行前先看[项目入口](../AGENTS.md)。

## 1. P01选股

- 表格：**P01选股**
- 链接：https://my.feishu.cn/sheets/RYZzse5orhB0YAtpFtIcg82wnRT
- 页签：每日信号 / 选股漏斗 / 持仓监控 / 策略说明 / 逐笔明细 / 前向对照 / 策略实验清单 / 运行日志
- 调度：09:00晨间、20:00主选股
- 唯一主系统，`p01_net`。参数摘要见[当前状态](STATUS.md)。`run` 推进影子账户，写表由外部编排。

## 2. 回马枪

- 表格：**回马枪**
- 链接：https://my.feishu.cn/sheets/LMGvsnjlZhrzBItTwHccdAocnIb
- 页签：回马枪信号 / 运行日志
- 调度：14:46 启动，14:50 纸面快照，14:51 分钟开盘价仅供模拟
- 扫描仅写本地纸面信号。单独执行 `scripts/feishu_hmq_sync.py` 才写表，按行追加，重复调用不去重。

## 3. 博主推荐

- 表格：**博主推荐**
- 链接：https://my.feishu.cn/sheets/CSPJsC6sKhVHs2ttZDJcvmEfnEf
- 页签：博主荐股追踪 / 博主推荐台账 / 博主胜率 / 板块追踪 / 运行日志
- 调度：盘中每10分钟、09:29、15:00、20:30板块追踪、20:40台账
- 上述扫描面向微博。B 站、知乎为独立历史研究，板块追踪用于观察市场环境。

## 4. 盘中主题

- 表格：**盘中主题**
- 链接：https://my.feishu.cn/sheets/D0mssNBjChz8cgtdQOBcRjYQntd
- 页签：框架说明 / 视频清单 / 研究假设 / 核心票库 / 运行日志
- 无交易调度；每周五 20:45 更新核心票库（非交易、不接P01）；远端表与本地 research/theme_intraday/core_stock_library.csv 同步。

## 共享资源

- 行情位于 `data/backtest/cache/marketx_live.pkl` 和 `data/minute`。各研究方向读取共享行情，数据维护脚本负责更新。
- `scripts/feishu_track_sheet.py`：飞书token；
- `scripts/feishu_projects.py`：业务脚本固定对应项目。共享运行日志先看 `FEISHU_PROJECT`，再看任务名和脚本名。备注不参与路由，缺失或重复的表格标识会报错；
- `scripts/feishu_runlog_sync.py`：运行日志自动路由到对应项目表；
- `config/v7.py`：P01 参数与四项目的 8 项预期调度配置；

## 插件与实验

[QuantBox](../dsh-plugin-v2/README.md) 用 `scripts/export_panel_v7.py` 生成本地展示。`scripts/screen_v7.py` 把选股中间结果放在临时目录，按 `--output` 输出。插件 `lib/lab` 使用独立副本，选股与回测分别默认写 `reports/_lab_pick.json` 和 `reports/_lab_bt.json`，不进入主系统候选与成交记录。

## 隔离规则

1. 非P01脚本不得写P01选股/持仓/卖点产物；
2. P01不得引用微博/主题/H01模块；
3. 每个项目只写自己的表；
4. P01参数改动必须全路径验证；
5. 离线检查用 `python scripts/check_project_isolation.py --offline`，去掉 `--offline` 会读取远程页签核验。

## 本地研究

[主观研究](../research/subjective/README.md)和[自主策略研究](../research/discovery/README.md)只有本地入口。前者由用户提供假设或具体股票与日期，后者按固定候选和开发、筛选、复核三段探索。共用行情、证券资格与费用函数，分别输出到 `artifacts/subjective/`（正式运行另用 `reports/subjective/`）和 `artifacts/discovery/`。没有远程表格、推送、影子持仓或交易调度。离线检查还核对两处入口和生产资源引用。

## 旧表

- 旧单表已改名：**旧版归档（已迁移停用）**
- 旧表只保留“迁移说明”页；不再写入。

> 仅为量化研究参考，不构成投资建议。
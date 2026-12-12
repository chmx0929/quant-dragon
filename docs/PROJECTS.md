# 四项目隔离与飞书表格（2026-12-11 分表）

四个项目各自使用独立飞书表格；旧单表已归档，仅保留迁移说明。

## 1. P01选股

- 表格：**P01选股**
- 链接：https://my.feishu.cn/sheets/RYZzse5orhB0YAtpFtIcg82wnRT
- 页签：每日信号 / 选股漏斗 / 持仓监控 / 策略说明 / 逐笔明细 / 前向对照 / 策略实验清单 / 运行日志
- 调度：09:00晨间、20:00主选股
- 唯一生产策略；参数hash `0c8b2d25e984d2e2`，未改。

## 2. 回马枪

- 表格：**回马枪**
- 链接：https://my.feishu.cn/sheets/LMGvsnjlZhrzBItTwHccdAocnIb
- 页签：回马枪信号 / 运行日志
- 调度：14:46纸面扫描
- 只推信号，不自动下单。

## 3. 博主推荐

- 表格：**博主推荐**
- 链接：https://my.feishu.cn/sheets/CSPJsC6sKhVHs2ttZDJcvmEfnEf
- 页签：博主荐股追踪 / 博主推荐台账 / 博主胜率 / 板块追踪 / 运行日志
- 调度：盘中每10分钟、09:29、15:00、20:30板块追踪、20:40台账
- 覆盖B站/微博/知乎博主分析；板块追踪为市场环境辅助。

## 4. 盘中主题

- 表格：**盘中主题**
- 链接：https://my.feishu.cn/sheets/D0mssNBjChz8cgtdQOBcRjYQntd
- 页签：框架说明 / 视频清单 / 研究假设 / 核心票库 / 运行日志
- 无交易调度；独立研究假设，不接P01。

## 共享资源

- `data/backtest/cache/marketx_live.pkl`、`data/minute`：只读；
- `scripts/feishu_track_sheet.py`：飞书token；
- `scripts/feishu_projects.py`：项目路由，优先env `FEISHU_PROJECT`，否则按脚本名/任务名推断；
- `scripts/feishu_runlog_sync.py`：运行日志自动路由到对应项目表；
- `config/v7.py`：仅P01参数；

## 隔离规则

1. 非P01脚本不得写P01选股/持仓/卖点产物；
2. P01不得引用微博/主题/H01模块；
3. 每个项目只写自己的表；
4. P01参数改动必须全路径验证；
5. 改动后运行`python scripts/check_project_isolation.py`。

## 旧表

- 旧单表已改名：**旧版归档（已迁移停用）**
- 旧表只保留“迁移说明”页；不再写入。

> 仅为量化研究参考，不构成投资建议。
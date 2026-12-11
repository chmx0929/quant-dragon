# 项目隔离说明（2026-12-11）

当前大项目下四个独立研究/交易项目，共享数据与飞书表格，但**逻辑、产物、调度、表格页签分开**。

| 项目 | 定位 | 主要入口 | 飞书页签 | 调度 |
|---|---|---|---|---|
| **P01选股** | 唯一生产策略：收盘选股、次日开盘、主板非ST | `config/v7.py`、`scripts/pick_v7.py`、`research/rebuild/topdown_v9.py` | 每日信号/选股漏斗/持仓监控/策略说明/运行日志/逐笔明细/前向对照/策略实验清单 | 09:00、20:00 |
| **H01回马枪** | 独立纸面策略，只推信号，不自动下单 | `scripts/huimaqiang_scan.py`、`scripts/feishu_hmq_sync.py` | 回马枪信号/运行日志 | 14:46 |
| **博主推荐** | B站/微博/知乎博主分析、盘中推荐台账与胜率 | `scripts/weibo_intraday_scan.py`、`scripts/feishu_blogger_ledger_sync.py`、`research/contest/bili_2026`、`research/zhihu_distill`、`research/up_distill` | 博主荐股追踪/博主推荐台账/博主胜率 | 09:00-14:50每10分钟、09:29、15:00、20:40 |
| **盘中主题框架** | 独立研究假设，尚不回测/不交易 | `research/theme_intraday/` | 无 | 无 |

> `板块追踪`页签是博主/主题研究的市场观察辅助工具，不属于P01策略，也不直接下单。

## 共享资源（只读或明确分页）

- `data/backtest/cache/marketx_live.pkl`、`data/minute`：所有项目只读；
- `config/feishu_sheet.json`：共享表格；各项目只写自己的页签；
- `scripts/feishu_runlog_sync.py`：所有项目共用“运行日志”页签；
- `config/v7.py`：仅P01参数；其他项目不得修改；
- `data/live/v7_positions.json`、`reports/pick_v7.json`：仅P01写入。

## 隔离规则

1. 非P01项目不得 import/写入P01的选股、持仓、卖点产物；
2. P01不得 import 微博/主题/H01的模块；
3. 各项目只写自己的`reports/`、`artifacts/`子目录与飞书页签；
4. P01参数只改`config/v7.py`，改动必须走全路径验证；
5. 新项目先登记到本文档，再建调度；
6. 改动后运行`python scripts/check_project_isolation.py`。

## 当前飞书页签（13个）

每日信号 / 选股漏斗 / 持仓监控 / 策略说明 / 运行日志 / 逐笔明细 / 前向对照 / 策略实验清单 / 回马枪信号 / 博主荐股追踪 / 板块追踪 / 博主推荐台账 / 博主胜率

## 当前P01指纹

- profile：`p01_net`
- params hash：`0c8b2d25e984d2e2`
- 基准：156笔 / 净+8221.63% / MDD26.79% / 胜率48.7%

> 仅为量化研究参考，不构成投资建议。
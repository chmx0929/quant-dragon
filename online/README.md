# 线上选股系统

当前由 [A21337 限价单仓](../docs/A21337_STRATEGY.md) 生成模型计划。`a21337_limit_v3`，参数指纹 `81cfd6ee071b992a`。`python -m online` 和 [scripts/a21337.py](../scripts/a21337.py) 默认只读。正式运行时间、故障处理和可复制的调度说明见[交接](../docs/A21337_HARNESS.md)。

| 模块 | 职责 |
|---|---|
| [provider](a21337/provider.py) · [anchors](a21337/anchors.py) · [snapshot](a21337/snapshot.py) | 只读获取交易日历、主档和当时可知的价格，长停牌补盯市锚点，封存输入 |
| [risk](a21337/risk.py) · [disclosure](a21337/disclosure.py) | 按主体和事件隔离调查及限售风险，校验人工复核时间 |
| [同群](../engine/a21337_peer.py) · [model](a21337/model.py) · [labels](a21337/labels.py) | T−1 截止的同伴图、收盘分支与全池排名，选定后解释名称 |
| [preopen](a21337/preopen.py) · [prints](a21337/prints.py) | 晨间只放行、取消及换算限价，收盘后才校验开盘成交依据 |
| [portfolio](a21337/portfolio.py) · [checks](a21337/checks.py) | 限价预留、T+1、触发和延卖、现金、持股估值及前序一致性 |
| [archive](a21337/archive.py) · [service](a21337/service.py) | 唯一 v1 空仓交接、晨核发布回读凭据、收盘摘要链、同日幂等与离线复算 |
| [report](a21337/report.py) · [CLI](a21337/cli.py) | 结果转述、独立工作簿逐行核验、仅凭已封存档案补表 |

日常运行不能依赖 `research/`、`artifacts/` 或旧 P01。`python -B -m online doctor --json` 检查本机配置及档案，`python -B -m online audit --json` 从已封存输入复算。详见[验收说明](../docs/A21337_PRODUCTION.md)。

[P01](p01/) 仅保留存档和历史测试依赖。旧开盘模拟已移至[研究对照](../research/a21337/tuned2026/)，不允许生成或重发交易计划。

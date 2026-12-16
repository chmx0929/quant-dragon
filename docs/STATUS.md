# 当前状态与运行边界 · 2026-12-16

[项目入口](../AGENTS.md) · [A21337 规则](A21337_STRATEGY.md) · [生产化与切换](A21337_PRODUCTION.md) · [任务](A21337_HARNESS.md) · [飞书表](A21337_FEISHU.md) · [历次变更](CHANGELOG.md)

## 一、当前状态

**迁移阶段二：P01 已归档；A21337 桥接首日任务已执行（12/16 20:00），市场门 19/32 未通过，无候选/空仓；12/17 09:00 核对空仓计划；独立生产引擎尚未完成，桥接仅支持 12/16。**

- 旧 P01 p01_peer_12_4_19 已归档：tag p01-peer-12-4-19-final；快照 archive/p01_peer_12_4_19_20261216/；原验收 96 笔、+1,255.99%、回撤 21.62%；旧任务正文已备份；
- A21337（a21337_v1）新目标：323 业务概念、超跌修复/放量启动双分支；规则见 [A21337_STRATEGY](A21337_STRATEGY.md)；
- 新飞书表：https://my.feishu.cn/sheets/EnCLsqYW9hzwGjtXLzAc2Hfjn5e ；历史已导入；12/15 回放与 12/16 live 行（无候选/空仓、8列漏斗）已写入；
- 新入口 scripts/a21337.py 为研究延伸管线桥接（仅 20261216）；12/16 已生成空仓计划 data/live/a21337/plan_20261216.json；
- **未完成**：独立在线引擎、323 概念/业务证据/风险/情绪数据链路、账户与退出、长期自动写表、回测对照、故障注入、回滚演练、持续任务。

## 二、A21337 历史对照（历史模拟，非实盘）

| 区间 | A21337 胜/平仓 | 胜率 | 累计收益 | 最大回撤 | P01 同池 胜/平仓 | P01 胜率 | P01 累计 | P01 回撤 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2022–2026-12-04 | 54/68 | 79.41% | +9,340.55% | 10.52% | 60/92 | 65.22% | +1,970.35% | 18.40% |
| 2018–2021 早期压力 | 24/45 | 53.33% | +66.31% | 37.46% | — | — | — | — |

零费用、同风险池、全额复投、单仓；多次选参、非 PIT、12 月 7–15 日接续未完成、12 月 16 日未纳入。详见 [A21337 分析](../artifacts/p01_business_replacement_20261215/analysis_a21337/README.md) 与 [RESULTS](../research/p01/business_grid/RESULTS.md)。不构成投资建议。

## 三、任务

| 时间 | 旧任务 | 当前状态 |
|---|---|---|
| 09:00 | A21337 晨间核对 | active（一次性 2026-12-17）；核验 12/16 计划 |
| 20:00 | A21337 收盘计划 | active（一次性 2026-12-16）；桥接生成首个计划 |

新任务正文与限制见 [A21337_HARNESS](A21337_HARNESS.md)。桥接仅首日；后续需独立引擎。

## 四、数据与核验

- 当前只读检查：python -m pytest、scripts/check_project_isolation.py --offline、scripts/gen_scripts_index.py --check、scripts/gen_strategy_library_doc.py --check；
- 旧 P01 核对入口保留在 [归档](../archive/p01_peer_12_4_19_20261216/README.md)；
- 行情、历史归档、账户、artifacts 主要在本机，不随 Git 完整分发；见 [DATA_MANIFEST](DATA_MANIFEST.md)、[PIT_ARCHIVE_SOP](PIT_ARCHIVE_SOP.md)。

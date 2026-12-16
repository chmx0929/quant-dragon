# Quant-Dragon 项目入口

适用本仓库。WorkBuddy、DeepSeek Harness 和其他助手先读本页。最近核对日期为 2026-12-16。当前处于 **P01 归档 → A21337 迁移阶段二（桥接首日）**：2026-12-16 20:00 已由研究延伸管线桥接生成首个 live 计划（市场门 19/32 未通过，无候选/空仓），2026-12-17 09:00 核对；独立生产引擎未完成。

## 部署边界（2026-12-16）

- **旧 P01 已归档**：p01_peer_12_4_19，参数指纹 5fd30d26240fba23；96 笔、+1,255.99%、回撤 21.62%；Git tag p01-peer-12-4-19-final；快照 archive/p01_peer_12_4_19_20261216/。旧 09:00/20:00 任务已暂停，旧 P01 工作簿 RYZzse5orhB0YAtpFtIcg82wnRT 只保留审计。不得再运行旧 P01 计划、补跑或回退。
- **A21337（a21337_v1）为迁移目标**：323 业务概念、超跌修复/放量启动双分支；规则见 docs/A21337_STRATEGY.md，生产化清单见 docs/A21337_PRODUCTION.md。scripts/a21337.py 当前为桥接首日（仅 20261216），依赖研究延伸管线（forward_source → forward_panel → forward_choices → reviewed strict continuation → anchor_extension）；独立引擎、数据链路、长期自动写表与验收尚未完成。
- **新飞书表**：https://my.feishu.cn/sheets/EnCLsqYW9hzwGjtXLzAc2Hfjn5e （历史已导入；12/15 回放与 12/16 live 已写入）。旧 P01 表不再写新计划。
- **当前任务**：20:00（12/16）桥接首日已执行（空仓计划）；09:00（12/17）晨间核对待执行；两项均为一次性，其余未启用。见 docs/A21337_HARNESS.md；禁止重发旧 P01。
- **无券商自动下单**；只生成研究计划与核对登记成交。

## 关键文档

| 问题 | 查看 |
|---|---|
| 当前状态与迁移阶段 | [STATUS](docs/STATUS.md)、[A21337_PRODUCTION](docs/A21337_PRODUCTION.md) |
| A21337 完整规则 | [A21337_STRATEGY](docs/A21337_STRATEGY.md) |
| 任务与启用条件 | [A21337_HARNESS](docs/A21337_HARNESS.md) |
| 新飞书表 | [A21337_FEISHU](docs/A21337_FEISHU.md) |
| P01 历史 | [归档](archive/p01_peer_12_4_19_20261216/README.md)、[交接](docs/P01_ROLES_RELEASE.md) |
| 研究证据 | [business_grid](research/p01/business_grid/README.md)、[暂停清单](research/p01/business_grid/PAUSED.md) |
| 文档地图 | [docs/INDEX.md](docs/INDEX.md)、[README](README.md) |

## 检查与维护

本机环境为 E:/anaconda3/python.exe，路径参数使用正斜杠。以下入口不发送交易计划。

~~~powershell
python -m pytest
python scripts/check_project_isolation.py --offline
python scripts/gen_scripts_index.py --check
python scripts/gen_strategy_library_doc.py --check
~~~

- scripts/a21337.py 当前为 20261216 桥接首日入口（依赖研究延伸管线）；scripts/a21337_funnel_counts.py 负责选股漏斗分项计数落盘；独立引擎未完成。不要用旧 P01 入口或手工补算替代。
- 整理代码不能批量删除或搬迁 data/、research/selection_lab/ 等混有本地行情和缓存的目录。
- 研究、回测、历史归档不能当作实盘凭据；A21337 历史结果是非 PIT、多次选参的模拟，不构成投资建议。

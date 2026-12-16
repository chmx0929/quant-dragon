# Quant-Dragon 项目入口

适用本仓库。WorkBuddy、DeepSeek Harness 和其他助手先读本页。最近核对日期为 2026-12-16。当前处于 **P01 归档 → A21337 迁移阶段一**，生产引擎未完成，旧任务暂停，**没有自动 live 计划**。

## 部署边界（2026-12-16）

- **旧 P01 已归档**：p01_peer_12_4_19，参数指纹 5fd30d26240fba23；96 笔、+1,255.99%、回撤 21.62%；Git tag p01-peer-12-4-19-final；快照 archive/p01_peer_12_4_19_20261216/。旧 09:00/20:00 任务已暂停，旧 P01 工作簿 RYZzse5orhB0YAtpFtIcg82wnRT 只保留审计。不得再运行旧 P01 计划、补跑或回退。
- **A21337（a21337_v1）为迁移目标**：323 业务概念、超跌修复/放量启动双分支；规则见 docs/A21337_STRATEGY.md，生产化清单见 docs/A21337_PRODUCTION.md。线上入口 scripts/a21337.py 目前是 fail-closed 占位；引擎、数据链路、自动写表、验收尚未完成。
- **新飞书表**：https://my.feishu.cn/sheets/EnCLsqYW9hzwGjtXLzAc2Hfjn5e （历史已导入；live 页待引擎）。旧 P01 表不再写新计划。
- **当前任务**：两项旧任务 paused；新正文见 docs/A21337_HARNESS.md。验收完成前不得恢复；首晨只发切换提示，禁止重发旧 P01。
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

- 当前没有可选的生产 run/push；scripts/a21337.py 只输出 fail-closed 告警并退出 1。不要用 research 脚本、旧 P01 入口或手工补算替代。
- 整理代码不能批量删除或搬迁 data/、research/selection_lab/ 等混有本地行情和缓存的目录。
- 研究、回测、历史归档不能当作实盘凭据；A21337 历史结果是非 PIT、多次选参的模拟，不构成投资建议。

# Quant-Dragon 项目入口

适用本仓库。WorkBuddy、DeepSeek Harness 和其他助手先读本页。最近核对日期为 2026-12-15。

## 部署边界

**P01 价格联动角色单仓 `p01_peer_12_4_19` 已于 2026-12-13 17:19（上海时间）完成 Harness 与飞书切换。** 09:00/20:00 两项任务已原位更新并回读，任务正文哈希分别 202d2844/521e556b；P01 工作簿 install+verify 通过，指纹 `5fd30d26240fba23`，replay=96，previous_backtest=156。原 7 项研究任务已退出调度，但保留全部历史表、代码和文件。2026-12-14 首晨只发切换提示，禁止执行或重发 12 月 11 日旧拟单；12 月 14 日收盘信号开始使用新引擎。原 `p01_net`（2026-12-08 收盘启用）保留作基础参数、旧仓退出及历史复核。**2026-12-15 起**选股池新增风险排除层（未来30日解禁、证监会未结案），自 12-15 收盘信号生效，参数指纹不变、历史96笔回放不变；风险数据未就绪暂停新增。

| 问题 | 首先查看 | 判断依据 |
|---|---|---|
| 当前档案与实际任务 | [状态](docs/STATUS.md)、[任务正文](docs/P01_ROLES_HARNESS.md)、[本地验收和交接](docs/P01_ROLES_RELEASE.md) | `config.v7.online_snapshot(as_of)` 按信号日选档，缺省显示部署版本。角色参数 [roles_online](config/roles_online.py) 指纹 `5fd30d26240fba23`。单看 `config.v7.RULE_PROFILE` 会读到基础档案 |
| 何时推送 | [入口](online/p01/quant_v7.py)、[编排](online/p01/roles_run.py) | 仅 2 项工作日任务。09:00 `push --harness`，20:00 `run --harness`。按交易日历核对，Harness 转发一份正文。调度以平台为准 |
| 为什么入选或落选 | [选股](online/p01/roles_pick.py)、[市场数据](online/p01/roles_market.py)、[角色库](engine/v7_peer.py)、归档中的 `funnel_file` | `codes` 为每层剔除项，`gate_blocked` 表示未评估。选股池先排主板外/ST/上市不足60日，并自 2026-12-15 起排未来30日解禁与证监会未结案，再做涨幅、避弱、强群和 insec。今天确认的行情不能今天用 |
| 是否真的计划开仓 | [账户](online/p01/roles_account.py)、[判定](online/p01/roles_exit.py) | 只认 `context.entry_plan.buy_code`。收盘空仓且对账、风控、输入均通过。官方参考价上浮 3% 向上取整到分，开盘达到即放弃，不换仓、不递补 |
| 为什么卖出或保留 | [买卖规则](docs/V7_STRATEGY.md)、[操作手册](docs/V7_PLAYBOOK.md)、[账户停机](docs/P01_KILL_SWITCH.md) | 锁定信号日行情群，弹性或小弟组走弱独立卖出。情绪保护仅暂缓回撤 5% 或含买入日满 4 个交易日，旧待卖继续。原仓按旧档处理 |
| 是否实际成交、账户还有什么 | `data/live/v7_fills.jsonl`、`data/live/v7_positions.json` 和 [流水回放](engine/v7_ledger.py) | 前者是已登记成交，后者是持仓视图。记录缺失不说明空仓。以券商实际回报复核，保留登记时间与成交时间的区别 |
| 在哪里查看或对比回测 | [方案回测与实盘追踪](dashboard.html)、[使用与重建](research/dashboard/README.md) | 完整 Codex 看板：项目总览/策略回放/方案对比/参数实验/实盘追踪/研究索引。按交易日截取会沿用旧仓，事件没有账户净值。查看同一行的费用、来源与偏差提示 |
| 怎样复算角色单仓 | [回放验收](research/p01/verify_online.py)、[研究索引](research/p01/roles/FILTERS.md) | `--extra 12 4 19` 对应 96 笔、+1,255.99%。`--grid` 和 `--extra 0 4 19` 是其他方案。生产不读取研究订单。2026 年已参与选参 |
| 旧结果如何比较 | [P01 时点复核](docs/P01_TIMING.md)、[研究约束](docs/RESEARCH_GOVERNANCE.md) | 原 156 笔含事后成分，133 笔允许同开盘换仓，114 笔按 20:00 截止且收盘空仓才新增。研究收益不能作实盘业绩 |

## 两个业务入口

1. [线上系统](online/README.md)使用 [roles_run](online/p01/roles_run.py)，原 `scripts/quant_v7.py` 路径兼容转发。初装迁移 P01 原8页，现加角色库/角色历史共10页；日常收盘同步信号、漏斗、持仓、逐笔、角色页和日志，保留旧影子及旧回测历史。禁止把旧 pick、exit、paper、shadow 和独立写表脚本串成新的生产链。系统无券商自动下单。
2. [策略研究](research/README.md)按 [registry.py](research/registry.py) 区分在研与留档。[概念角色](research/concept_roles/README.md)和 [P01 改进](research/p01/README.md)继续研究。待早晚任务和远端表验证通过后再移除 7 项研究调度，回马枪、博主推荐、盘中主题的历史表均保留，周更展示与价格角色库相互独立。门槛试验、手选股票及日线条件工具按研究文档使用，研究排名不能修改线上参数。

- `config/`、`datahub/`、`engine/`、`scripts/`、`quant/`、插件与测试是支撑代码。整理代码不能批量删除或搬迁 `data/`、`research/selection_lab/` 等混有本地行情和缓存的目录。`industry_map.pkl` 仍有生产与复核依赖。

## 日期和证据

按上海时区核对 `run_date` 与 `as_of`。从 `data/live/daily_<信号日>.json` 的 `pick_file` 进入正式 `data/live/v7/pick_<信号日>_<时间>.json`。同时核对 `context.role_book` 和 `reports/v7_funnel_<信号日>.json`。晨间仅允许紧邻的上一交易日、下一交易日相符、参数与账户摘要未变的正式归档。首晨跳过旧档。工作文件、历史重算目录、纸面记录、回测成交和回测净值不能作为实盘凭据。
- 处理冲突时，问当前行为查配置和实际消费它的函数，问当日行为查当日快照与流水。按日期命名的审计、`docs/CHANGELOG.md`、`.workbuddy/memory/` 下的日记与自动化记录、`archive/`、`.archive/` 均保留写作时背景。不要用旧文中的“当前”“唯一入口”覆盖现行说明。缺少证据时标明未知。

## 检查与维护

在项目根目录执行。本机环境为 `E:/anaconda3/python.exe`，路径参数使用正斜杠。以下核对入口不发送交易计划。

```powershell
python -m online --json
python -m research --all
python scripts/quant_v7.py schedule
python -m online.p01.roles_run check --date 20261211
python scripts/check_project_isolation.py --offline
python scripts/gen_strategy_tables.py --check
python scripts/gen_strategy_library_doc.py --check
python scripts/gen_scripts_index.py --check
python -m pytest
```

- `run`、`push` 可能推送，`--harness` 会写 P01 工作簿，`run --no-push` 仍可能改本地市场和正式归档。只读验收用 `roles_run check`，飞书只读核验用 `roles_sheet verify`。完整回放 `python -m research.p01.verify_online` 会重建独立验收文件。
- 改策略说明先核对配置、生产消费方和回测实现。层表源为 [engine/v7_layers.py](engine/v7_layers.py)，更新后跑 `python scripts/gen_strategy_tables.py --write`。实验清单源为 [STRATEGY_LIBRARY.json](docs/STRATEGY_LIBRARY.json)，更新后跑 `python scripts/gen_strategy_library_doc.py`。脚本说明改动后跑 `python scripts/gen_scripts_index.py`。生成区不手改。
- [QuantBox](dsh-plugin-v2/README.md) 是面板和实验工具。`dsh-plugin-v2/lib/lab/` 下为独立副本。`quant/`、`engine/pick.py`、`scripts/daily_panorama.py` 涉及其他研究和旧流程，不能据此判定 P01 参数。完整导航见[文档地图](docs/INDEX.md)。

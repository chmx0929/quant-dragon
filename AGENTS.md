# Quant-Dragon 项目入口

适用本仓库。WorkBuddy、DeepSeek Harness 和其他代码助手先读这里，再按任务查对应实现。最近核对日期为 2026-12-12。

## 先定位问题

| 要回答的问题 | 首先查什么 | 注意事项 |
|---|---|---|
| 现在运行哪套策略 | [当前状态](docs/STATUS.md)、[P01 参数](config/v7.py) 的 `RULE_PROFILE` 和 `RULE_EFFECTIVE_DATE` | 主系统为 `p01_net`，自 2026-12-08 收盘信号起生效。`train_net` 和 `full_net` 是旧档案，影子组沿用的键名不代表切换 |
| 某日为什么入选或落选 | [选股器](scripts/pick_v7.py)、[排序](engine/v7_rank.py)、归档 `funnel_file` 指向的漏斗内的 `stages` 和 `check` | `codes` 记录该层剔除项。`gate_blocked` 有未评估证券。市场涨停和情绪是另两项过滤，不能只看 `market_pass` |
| 某日是否计划新开仓 | [主流程](scripts/quant_v7.py) 的 `entry_plan` 和当日归档 `context.entry_plan` | 候选不等于买入计划。核对 `mode`、`buy_code`、对账状态、待卖和停机。`rotate` 需旧仓完全成交且资金可用 |
| 为什么卖或暂缓 | [收盘入口](scripts/exit_v7.py)、[卖点判定](engine/v7_exit.py)、[操作手册](docs/V7_PLAYBOOK.md) | 常规卖点、待卖委托和[账户停机](docs/P01_KILL_SWITCH.md)分开看。上证跌破 MA7 只披露 |
| 是否实际成交、账户还有什么 | `data/live/v7_fills.jsonl`、`data/live/v7_positions.json` 和 [流水回放](engine/v7_ledger.py) | 前者是已登记成交，后者是持仓视图。记录缺失不说明空仓。以券商实际回报复核，保留登记时间与成交时间的区别 |
| 结果能否比较 | [P01 时点复核](docs/P01_TIMING.md)、[成分时点](docs/PIT_IMPACT_20261211.md)、[研究约束](docs/RESEARCH_GOVERNANCE.md) | 先对齐样本、名单时点、成本、成交假设和收益单位。P01 冻结 156 笔含事后成分，按日观察并允许同开盘换仓为 133 笔，20:00 截止且收盘空仓才发新单为 114 笔。2026 年已参加选参 |
| 什么任务会运行 | [时间与分工](docs/STATUS.md)、[任务配置](config/v7.py) 的 `SCHEDULE`、[项目隔离](docs/PROJECTS.md) | 预期清单共 8 项生产/追踪任务；另有 1 项盘中主题核心票库周更（周二20:45，共9项）。外部调度平台的启停、上次运行结果要查该平台。历史日志或本机任务列表都不能单独证明现状 |

## 六个方向，四个飞书项目

1. **P01 选股**是唯一主系统。沪深主板非 ST，单仓，收盘决策。下一交易日开盘尝试成交。完整买卖规则和时间窗口见 [P01 规则](docs/V7_STRATEGY.md)。标准回放从 [p01_timing](research/rebuild/p01_timing.py) 或 `config.v7.as_command` 进入。[底层内核](research/rebuild/topdown_v9.py)裸跑或只给区间、行情、输出也用标准口径。传入高级研究参数时要核对 `meta`，部分旧实验使用静态成分。
2. **盘中主题**是独立研究。[分钟回放 V7](research/theme_intraday/BACKTEST_V7.md)分开报告已观测成员、价格相关性代理、静态回填。飞书核心票库供展示，不能替代当时可见成分。
3. **博主推荐**是独立追踪。[盘中扫描](scripts/weibo_intraday_scan.py)和[日终台账](docs/WEIBO_KOL_RADAR_V1.md)统计方向。旧文字样本、B 站和知乎实验各有单独的分母和时点，不能混成当前荐股胜率。
4. **尾盘回马枪 H01**仅供纸面观察。[参数](config/huimaqiang.py)与[扫描说明](docs/STRATEGY_HUIMAQIANG_LIVE_SOP.md)独立。14:46 启动，14:50 观察，14:51 是历史模拟成交时点。已撤回原先按涨停价买入的回测结论。
5. **[主观研究](research/subjective/README.md)** 用来验证用户提出的想法。先区分[手选日期与股票](research/subjective/examples/manual.json)和[按日线条件选股](research/subjective/examples/screen.json)。复制 JSON，写明收盘可见条件、排序与退出规则。日常试验用 `python -m research.subjective 方案路径 --explore`。
6. **[自主策略研究](research/discovery/README.md)** 独立寻找新策略。`python -m research.discovery` 重放 D01、D02 已固定的方案。分开看开发期、筛选期和复核期，不能凭全期收益替换主系统。

后两个方向只做本地研究，不读写实盘账本，不设飞书表或新增调度。原四方向增补探索在本机 `artifacts/further_20261212/`。2027 年起封存，所有探索遵循[研究约束](docs/RESEARCH_GOVERNANCE.md)。

## 找对日期和产物

- 时间按上海时区。`run_date` 是程序运行日，`as_of` 或信号 `date` 是行情基准日，交易日顺延以交易日历为准。先读取 `data/live/daily_<run_date>.json` 的 `pick_file`，再核对其指向的 `data/live/v7/pick_<as_of>_<时间戳>.json`。同日可能重跑，核对 `generated_at` 和日期。
- 正式漏斗为 `reports/v7_funnel_<as_of>.json`。另有 `scripts/funnel_v7.py` 导出的 `reports/funnel_v7.json`，缺档时可能重算。当 `context.historical_replay=true` 时，`daily_<as_of>.json`、选股快照和漏斗都在 `data/live/v7/replay/`，不拿今天的实盘仓位重建旧日卖点。`reports/pick_v7.json` 和 `reports/exit_v7.json` 是可覆盖的工作文件。查历史应读同时点快照。`data/live/paper_v7.json`、`data/live/v7_shadow/`、`reports/v7_nav.json` 分别为纸面信号、影子账户、回测日净值。
- 处理冲突时，问当前行为查配置和实际消费它的函数，问当日行为查当日快照与流水。按日期命名的审计、`docs/CHANGELOG.md`、`.workbuddy/memory/` 下的日记与自动化记录、`archive/`、`.archive/` 均保留写作时背景。不要用旧文中的“当前”“唯一入口”覆盖现行说明。缺少证据时标明未知。

## 检查与维护

在项目根目录执行。该工作区使用 `E:/anaconda3/python.exe`，其他环境应匹配 [依赖清单](requirements.txt)。路径参数使用正斜杠。以下是核对入口，不发送交易计划。

```powershell
python -c "from config import v7 as v; print(v.RULE_PROFILE, v.RULE_EFFECTIVE_DATE, v.params_snapshot()['sha256'])"
python scripts/quant_v7.py schedule
python scripts/check_project_isolation.py --offline
python scripts/gen_strategy_tables.py --check
python scripts/gen_strategy_library_doc.py --check
python scripts/gen_scripts_index.py --check
python -m pytest
```

- `quant_v7.py run` 会写本地数据，正常运行还会推送。`run --date YYYYMMDD` 指定当期日期仍可能写入正式归档并推送。`--no-push` 只关闭消息，仍可能更新影子账户和归档。`push` 默认按文件名取最后一份正式快照重发，不校验是否对应上一交易日。先核对日期与计划。博主盘中扫描、H01 实时扫描和飞书写入脚本均有外部依赖，不能用作只读探针。离线复查命令见[审计](overview.md)。
- 改策略说明先核对配置、生产消费方和回测实现。层表源为 [engine/v7_layers.py](engine/v7_layers.py)，更新后跑 `python scripts/gen_strategy_tables.py --write`。实验清单源为 [STRATEGY_LIBRARY.json](docs/STRATEGY_LIBRARY.json)，更新后跑 `python scripts/gen_strategy_library_doc.py`。脚本说明改动后跑 `python scripts/gen_scripts_index.py`。生成区不手改。
- [QuantBox](dsh-plugin-v2/README.md) 是面板和实验工具。`dsh-plugin-v2/lib/lab/` 下为独立副本。`quant/`、`engine/pick.py`、`scripts/daily_panorama.py` 涉及其他研究和旧流程，不能据此判定 P01 参数。完整导航见[文档地图](docs/INDEX.md)。

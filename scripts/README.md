# 命令索引

由 gen_scripts_index.py 生成。正式任务的运行窗口和参数见[任务交接](../docs/A21337_HARNESS.md)。
以下模块由项目入口按需调用。开发和验收使用[离线检查](../docs/A21337_PRODUCTION.md)。

## 模型与飞书

- [a21337.py](a21337.py) 用于GH45 计划、晨核及离线核账，与 python -m online 共用入口。
- [feishu_projects.py](feishu_projects.py) 用于专用工作簿路由和标识冲突检查。
- [feishu_track_sheet.py](feishu_track_sheet.py) 用于读取本机应用凭据和飞书租户令牌。
- [feishu_merged.py](feishu_merged.py) 用于独立页签接口和写后回读。

## 离线检查与文档

- [check_project_isolation.py](check_project_isolation.py) 用于离线核实版本、源数据、工作簿和模块隔离。
- [gen_scripts_index.py](gen_scripts_index.py) 用于生成本页，--check 只读比较。
- [gen_strategy_tables.py](gen_strategy_tables.py) 用于根据配置生成规则表，--check 只读比较。

## 数据与独立面板依赖

以下为保留的数据服务、QuantBox 及其计算依赖。它们不属于 A21337 定时任务，不能提供正式计划、晨核、持仓或版本信息。

- [backtest_ab_tx.py](backtest_ab_tx.py)
- [backtest_conditions.py](backtest_conditions.py)
- [backtest_orderflow.py](backtest_orderflow.py)
- [backtest_plan_portfolio.py](backtest_plan_portfolio.py)
- [backtest_portfolio.py](backtest_portfolio.py)
- [backtest_schemes.py](backtest_schemes.py)
- [backtest_signal_strategy.py](backtest_signal_strategy.py)
- [build_fund_panel.py](build_fund_panel.py)
- [build_fund_snap.py](build_fund_snap.py)
- [build_playbook.py](build_playbook.py)
- [build_portfolio_report.py](build_portfolio_report.py)
- [build_stock_taxonomy.py](build_stock_taxonomy.py)
- [export_panel_v7.py](export_panel_v7.py)
- [export_quantbox_concepts.py](export_quantbox_concepts.py)
- [export_quantbox_first_limit.py](export_quantbox_first_limit.py)
- [export_quantbox_health.py](export_quantbox_health.py)
- [export_quantbox_portfolio.py](export_quantbox_portfolio.py)
- [export_quantbox_regime.py](export_quantbox_regime.py)
- [export_quantbox_schemes.py](export_quantbox_schemes.py)
- [export_strategy.py](export_strategy.py)
- [fetch_alt_basic.py](fetch_alt_basic.py)
- [fetch_alt_flow.py](fetch_alt_flow.py)
- [fetch_margin.py](fetch_margin.py)
- [fetch_tail30.py](fetch_tail30.py)
- [harvest_ths_labels.py](harvest_ths_labels.py)
- [low_absorb.py](low_absorb.py)
- [merge_news.py](merge_news.py)
- [parse_strategy_nl.py](parse_strategy_nl.py)
- [quantbox_refresh.py](quantbox_refresh.py)
- [rebuild_tail30_cache.py](rebuild_tail30_cache.py)
- [screen_v7.py](screen_v7.py)
- [strategy_health.py](strategy_health.py)

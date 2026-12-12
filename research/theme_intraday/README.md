# 盘中主题交易框架

从“来去由心”视频中提炼盘前预案、盘中确认、低吸与卖点假设。**独立研究，未进入纸面账户，不接入 P01。**

## 当前结论

[分钟回放 V7 修正版](BACKTEST_V7.md)统一了原价和跨日复权口径，按回撤确认日启用角色，按信号下一分钟成交。已观测成员只有 18 个可用信号日。历史相关性代理中，回踩后等待确认的 46 笔净胜率为 50.00%，笔均 +0.615%，去掉最佳 3 笔后均值转负，尚未证实有稳定优势。

[首次回踩加分时均价下限](OPTIMIZATION_VWAP.md)以 V7 原回踩为基准，独立复核 560 条事件。代理组净胜率由 35.66% 提高到 42.34%，笔均净收益由 −0.476% 提高到 +0.142%，去最佳 3 笔后仍为 −0.076%。按预注册否决，已观测成员组也未改善。

[核心票历史库](CORE_HISTORY.md)区分统计峰值与确认日。静态名单只供展示及事件比较，不能回填真实历史成员。证券主题已按行业指数代码补齐。 飞书核心票库同时落盘到 [core_stock_library.csv](core_stock_library.csv)、[core_stock_library.meta.json](core_stock_library.meta.json)，发布后读回逐行校验。

## 离线复现

在仓库根目录运行。第一条独立生成分钟结果，第三和第四条以第二条生成的本地核心库为输入。最后一条是无需行情缓存的单元测试。

```powershell
E:/anaconda3/python.exe research/theme_intraday/scripts/backtest_minute_v7.py
E:/anaconda3/python.exe research/theme_intraday/scripts/build_core_history_full.py
E:/anaconda3/python.exe research/theme_intraday/scripts/core_pool_methods.py
E:/anaconda3/python.exe scripts/feishu_theme_core_sync.py --dry-run
E:/anaconda3/python.exe -m pytest tests/test_theme_intraday_audit.py
```

第一条默认改写本目录 `backtest_v7_corrected.json`，可用 `--out` 另存。第二条改写 `artifacts/theme_intraday/core_history_full.json`，第三条更新本目录 `core_pool_corrected.json`。第四条省略 `--dry-run` 会发布「盘中主题」项目的核心票库，展示用名单没有进入 V7 分钟选股。

日线、复权因子、证券主表、涨停列表、停牌区间、每日价格边界、分钟线和同花顺数据依赖本地缓存。缺少个股边界或分钟线会在回放中计数。表格脚本带 `--dry-run` 时不连接飞书。

如需重建本次补充数据，在第一条命令后加 `--supplement-from 20261207`，使用项目现有 Tushare 授权与限流器读取行情。本方向新增文件位于 `data/theme_intraday/limits/`，只填共享数据缺口，不改写主系统行情。后续回放默认离线。

## 研究记录

- [框架原文](FRAMEWORK_V1.md)和 `theme_config.json` 留存视频中的角色示例。人工示例可能含非主板和转写错误，不作为回放股票池。
- [V1](BACKTEST_V1.md)、[V2](BACKTEST_V2.md)、[V3](BACKTEST_V3.md)、[V4](BACKTEST_V4.md)、[V6](BACKTEST_V6.md) 和 `backtest_v1.json` 至 `backtest_v7.json` 是旧版审计证据。回测存在复权或时点问题，已移除过时的 V1 至 V6 执行入口。
- `core_history.json`、`core_history_full.json`、`core_persistence.json`、`core_pool_methods.json` 为原版历史快照，当前脚本不再读取。现行结果文件为 `backtest_v7_corrected.json` 和 `core_pool_corrected.json`。

## 视频样本（采集时快照）

| 视频 | 日期 | 时长 | 主题 |
|---|---:|---:|---|
| BV1BtCxzwEyU | 2026-12-11 | 450s | 华为链退潮+DeepSeek冷启动 |
| BV15WCJz6EHM | 2026-12-11 | 539s | 龙头抱团/缩量修复陷阱 |
| BV1yQCvziE96 | 2026-12-11 | 348s | 华为兑现/国产链分歧 |
| BV1TUkQzSE8w | 2026-12-11 | 508s | 题材运行规律/大题材起涨点 |
| BV17i1kzmEub | 2026-12-10 | 281s | 对流盘/龙头能量源 |
| BV18QKueDEM4 | 2026-11-15 | 2104s | 小白生存指南/概率与仓位 |

> 视频列表和转写见 `videos.json`、`transcripts/`；LLM提炼原文见 `analysis_llm.json`。

采集和转写脚本涉及外部数据源与模型服务，不属于离线回放步骤。显式运行 `scripts/fetch_up_videos.py` 后，可用 `scripts/asr_batch.py` 转写，再用 `scripts/distill_framework.py` 提炼框架。后两者优先读取 `DEEPSEEK_API_KEY`，视频访问沿用本地授权。指数增量更新由本目录下的 `scripts/fetch_ths_daily_full.py` 负责，支持 `--end YYYYMMDD`，接口中断时保留旧历史。

# 概念角色 · 盘中证据与周更展示库

[策略研究 / 概念角色](../concept_roles/README.md)统一管理日线与盘中检验。盘中独立买点因真实成员样本不足退出候选。本目录保留原周更脚本、输入、结果和历史表。新 P01 两任务与飞书回读通过后移除原周更调度。角色单仓每天按价格联动重建，不依赖这张展示表，详见[交接](../../docs/P01_ROLES_RELEASE.md)。回放代码见[分钟回放](../concept_roles/intraday/backtest_minute_v7.py)、[增量验证](../concept_roles/intraday/optimize_touch_vwap.py)和[历史事件对照](../concept_roles/intraday/core_pool_methods.py)。

从“来去由心”视频中提炼盘前预案、盘中确认、低吸与卖点假设。**仅作研究证据，未进入交易账户。**

## 当前结论

[分钟回放 V7 多角色](BACKTEST_V7.md)按回撤确认日启用角色，同股可同时担任多个角色，按信号下一分钟成交。已观测成员只有 18 个可用交易日。再确认 266 笔来自 10 个入场日，净胜率 42.48%，笔均 −0.204%。价格相关性代理 1,194 笔，净胜率 35.26%，笔均 −0.499%。两者都未建立优势。原单角色代理的 46 笔只供追溯。

[首次回踩加分时均价下限](OPTIMIZATION_VWAP.md)以历史单角色 V7 原回踩为基准，独立复核 560 条事件。代理组净胜率由 35.66% 提高到 42.34%，笔均净收益由 −0.476% 提高到 +0.142%，去最佳 3 笔后仍为 −0.076%。按预注册否决，已观测成员组也未改善。

[核心票历史库](CORE_HISTORY.md)区分统计峰值与确认日。静态名单只供展示及事件比较。周五 20:45 在当日收盘和完整行情通过核验后才允许发布，读回逐行校验后归档。上次本地发布见 [CSV](core_stock_library.csv) 和 [元数据](core_stock_library.meta.json)。新多角色库截至 12-11 的[本地预览](../../artifacts/role_lab_20261213/verified/display/preview.csv)未发布。[独立选股](../concept_roles/rotation/README.md)与 [P01 联动](../p01/roles/README.md)另行逐日建库。

## 离线复现

在仓库根目录运行。第一条独立生成分钟结果，第三和第四条以第二条生成的本地核心库为输入。最后一条是无需行情缓存的单元测试。

```powershell
E:/anaconda3/python.exe research/theme_intraday/scripts/backtest_minute_v7.py
E:/anaconda3/python.exe research/theme_intraday/scripts/build_core_history_full.py
E:/anaconda3/python.exe research/theme_intraday/scripts/core_pool_methods.py
E:/anaconda3/python.exe scripts/feishu_theme_core_sync.py --dry-run
E:/anaconda3/python.exe -m pytest tests/test_theme_intraday_audit.py
```

第一条默认写本目录 `backtest_v7_multirole.json`，用 `--out` 另存。第二条在通过盘后检查后改写 `artifacts/theme_intraday/core_history_full.json`。第三条默认生成 `core_pool_multirole.json`，支持 `--input` 和 `--out`。第四条仅读取默认历史库预览，旧库会标识为 `legacy-single`。省略 `--dry-run` 将尝试正式发布，不能用于离线自检。

日线、复权因子、证券主表、涨停列表、停牌区间、每日价格边界、分钟线和同花顺数据依赖本地缓存。缺少个股边界或分钟线会在回放中计数。表格脚本带 `--dry-run` 时不连接飞书。

如需重建本次补充数据，在第一条命令后加 `--supplement-from 20261207`，使用项目现有 Tushare 授权与限流器读取行情。本方向新增文件位于 `data/theme_intraday/limits/`，只填共享数据缺口，不改写主系统行情。后续回放默认离线。

## 研究记录

- [框架原文](FRAMEWORK_V1.md)和 `theme_config.json` 留存视频中的角色示例。人工示例可能含非主板和转写错误，不作为回放股票池。
- [V1](BACKTEST_V1.md)、[V2](BACKTEST_V2.md)、[V3](BACKTEST_V3.md)、[V4](BACKTEST_V4.md)、[V6](BACKTEST_V6.md) 和 `backtest_v1.json` 至 `backtest_v7.json` 是旧版审计证据。回测存在复权或时点问题，已移除过时的 V1 至 V6 执行入口。
- `core_history.json`、`core_history_full.json`、`core_persistence.json`、`core_pool_methods.json` 为原版历史快照，当前脚本不再读取。 单角色复核 `backtest_v7_corrected.json` 和 `core_pool_corrected.json` 也按历史结果保留。多角色本机归档为 [minute.json](../../artifacts/role_lab_20261213/verified/display/minute.json) 和 [core_events.json](../../artifacts/role_lab_20261213/verified/display/core_events.json)。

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

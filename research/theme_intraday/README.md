# 盘中主题交易框架（独立研究）

> 独立于 P01 的研究项目：从B站“来去由心”的视频中提炼盘中主题交易规则，后续用分钟/竞价/涨停数据做可检验化。**不接入 P01，不改变 P01 参数。**

## 目标

1. 提炼“盘前预案—盘中确认—低吸—卖出”的主题交易流程；
2. 把主观盘感拆成可观测变量：龙头封单、开板、前排定调、容量中军净额、分时均线、5日线、异动线；
3. 设计可回测的假设，验证后再决定是否进入独立纸面账户；
4. 与P01严格隔离：P01仍是收盘选股、次日开盘、主板非ST。

## 当前样本

| 视频 | 日期 | 时长 | 主题 |
|---|---:|---:|---|
| BV1BtCxzwEyU | 2026-12-11 | 450s | 华为链退潮+DeepSeek冷启动 |
| BV15WCJz6EHM | 2026-12-11 | 539s | 龙头抱团/缩量修复陷阱 |
| BV1yQCvziE96 | 2026-12-11 | 348s | 华为兑现/国产链分歧 |
| BV1TUkQzSE8w | 2026-12-11 | 508s | 题材运行规律/大题材起涨点 |
| BV17i1kzmEub | 2026-12-10 | 281s | 对流盘/龙头能量源 |
| BV18QKueDEM4 | 2026-11-15 | 2104s | 小白生存指南/概率与仓位 |

> 视频列表和转写见 `videos.json`、`transcripts/`；LLM提炼原文见 `analysis_llm.json`。

## 目录

```text
research/theme_intraday/
├── README.md
├── FRAMEWORK_V1.md
├── videos.json
├── analysis_llm.json
├── transcripts/
└── scripts/
    ├── fetch_up_videos.py
    ├── asr_batch.py
    └── distill_framework.py
```

## 核心票历史

- [CORE_HISTORY.md](CORE_HISTORY.md)：Tushare补数、7273段概念核心票、过去核心票后续表现

## 回测

- [BACKTEST_V1.md](BACKTEST_V1.md)：分钟级可行性回测（含前视限制，不能当结论）

## 核心票历史

- [CORE_HISTORY.md](CORE_HISTORY.md)：Tushare补数、7273段概念核心票、过去核心票后续表现

## 回测

- [BACKTEST_V1.md](BACKTEST_V1.md)：可行性原型（有前视）
- [BACKTEST_V2.md](BACKTEST_V2.md)
- [BACKTEST_V3.md](BACKTEST_V3.md)：冷启动/竞价/角色过滤版（仍无效）
- [BACKTEST_V4.md](BACKTEST_V4.md)：资金回流确认/多出口/训练测试（仍无稳健edge）
- [BACKTEST_V6.md](BACKTEST_V6.md)：过去核心票池+冷启动/确认（仍为负）
- [BACKTEST_V7.md](BACKTEST_V7.md)：最近一期核心票替换版（仍为负）：核心票/角色/分钟首板修正版（仍无效）

## 使用

```bash
E:/anaconda3/python.exe research/theme_intraday/scripts/fetch_up_videos.py
E:/anaconda3/python.exe research/theme_intraday/scripts/asr_batch.py
E:/anaconda3/python.exe research/theme_intraday/scripts/distill_framework.py
```

## 边界

- 这是“盘中主观交易”研究，不是已通过验证的策略；
- 视频里的个股名可能有ASR误差，框架层只保留角色，不把单只票当结论；
- 不接入P01、不自动下单、不使用P01资金。

> 仅为量化研究参考，不构成投资建议。
# 2018-2023 因子历史独立回补（2026-11-16）

## 目标

补 2018-01 ~ 2023-12 的 37 因子月度历史，用于更长 OOS。

- 72 个月末 × 37 因子 = 2,664 次 factor_value 调用
- 按 1000 次/天，约 3 天
- 不覆盖 2022-12 ~ 2026-10 主面板

## 独立路径

断点：

    data/backtest/cache/ts_factor_partial_2018_2023.pkl

原始响应：

    data/factors/raw_2018_2023/

最终面板（完成后）：

    data/backtest/cache/ts_factor_panel_20180101_20231231.pkl

主面板：

    data/backtest/cache/ts_factor_panel_20221201_20261031.pkl

## 执行方式

PowerShell：

    $env:TS_FACTOR_PARTIAL='E:/quant-dragon/data/backtest/cache/ts_factor_partial_2018_2023.pkl'
    $env:TS_FACTOR_RAW='E:/quant-dragon/data/factors/raw_2018_2023'
    E:/anaconda3/python.exe scripts/fetch_ts_factors.py --start 20180101 --end 20231231 --max-calls 950
    E:/anaconda3/python.exe scripts/fetch_ts_factors.py --audit

## 当前进度

- 2026-11-16：探针 1 次 + 300 次，旧断点 301 / 2,664
- 2026-11-17 21:30：stock_basic 股票池从 5,923 变为 5,924，旧 301 断点形状不兼容，脚本丢弃旧断点重建
- 2026-11-17：重新跑 950 次，新断点 950 / 2,664
- 2026-11-18 21:30：续跑 950 次，进度 1,900 / 2,664（71.32%）
- 2026-11-19 21:30：最后 764 次完成，2,664 / 2,664（100%）
- 最终面板：ts_factor_panel_20180101_20231231.pkl
- shape (72, 5924, 37)，实际 20180131~20231229
- vintage calls=2664
- 矩阵有限值 68.333%，NaN 31.667%（上市前/退市/停牌/因子池不覆盖，不填充）
- 主面板 ts_factor_panel_20221201_20261031.pkl 未改动
- 主面板未改动
- _save_partial 已修复：股票池/因子变化时允许重建，但仍禁止在兼容断点上写更少进度

## 定时

3 个一次性任务均已执行完毕，无后续任务。

每次最多 950 次。若额度不足会保留断点并报告。

## 完成后

1. 生成 ts_factor_panel_20180101_20231231.pkl
2. 审计 2,664/2,664
3. 用 2018-2023 做训练/验证，2024-2026 做真正 OOS
4. 重跑市值/行业中性、聚类、walk-forward

## 注意

- stock_basic 是当前快照，历史回补仍有幸存者偏差
- 2018-2023 因子覆盖可能低于 2022-2026
- 不修改主面板/现有策略

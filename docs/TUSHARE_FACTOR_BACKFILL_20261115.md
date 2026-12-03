# Tushare 量化因子断点续传（2026-11-15）

## 一、factor_value 因子库

脚本：scripts/fetch_ts_factors.py

- 37 因子 × 47 个月末 = 1,739 次调用
- 断点：data/backtest/cache/ts_factor_partial.pkl
- 原始响应：data/factors/raw/<date>_<factor>.parquet
- 续跑命令：

E:/anaconda3/python.exe scripts/fetch_ts_factors.py --max-calls 300
E:/anaconda3/python.exe scripts/fetch_ts_factors.py --audit

**2026-11-16 21:30 已完成：**

dates=47  factors=37  expected=1739
done=1739  coverage=100%
missing=0
panel_ready=true
shape=(47, 5923, 37)
实际日期：20221230 ~ 20261030

最终面板：

data/backtest/cache/ts_factor_panel_20221201_20261031.pkl
data/backtest/cache/ts_factor_panel_20221201_20261031.pkl.vintage

说明：

- 文件名中的 20221201_20261031 是请求区间
- 实际月末交易日为 20221230 ~ 20261030
- raw 文件 1680 个；部分断点记录来自早期 raw/矩阵，未重复落盘
- 完成后 PARTIAL 已删除；--audit 现在会自动回退审计最终 panel
- 无缺失，panel_ready=true
- 矩阵有限值 88.394%；NaN 11.606%
  - pre-first：850,926 个
  - post-first：344,470 个
  - 全 NaN 代码：4 只
  - 属于上市前/退市/停牌/因子池不覆盖的结构缺失，不做填充

## 二、stk_factor_pro 技术因子

脚本：scripts/update_stk_factor.py（新增）

- 现有面板：data/backtest/cache/stk_factor_panel.pkl
- 结构：1177 日 × 3487 股 × 60 列
- 最新日期：20261113
- NaN 比例：9.143%
- 本次补了 5 个缺失交易日：20261109~20261113
- 每日本地断点：data/factors/stk_factor/<date>.parquet

命令：

E:/anaconda3/python.exe scripts/update_stk_factor.py --audit
E:/anaconda3/python.exe scripts/update_stk_factor.py --end 20261113

## 三、断点设计

- ts_factor_partial.pkl 保存矩阵 + 已完成 (date, factor) 集合
- 原始 parquet 按 (date, factor) 落盘，接口失败/限额不丢已抓数据
- _save_partial 禁止用更少进度覆盖旧断点
- stk_factor 按日 raw parquet，重跑只补缺失日
- 两个面板都按代码/日期/列对齐，避免错位

## 四、下一步

1. 用完整 37 因子做 2024-2026 月度组合回测；
2. 做因子覆盖/相关性/正交性检查；
3. 技术因子面板已完整，可直接用于事件/择时研究。

## 产物

- scripts/fetch_ts_factors.py
- scripts/update_stk_factor.py
- data/backtest/cache/ts_factor_panel_20221201_20261031.pkl
- data/backtest/cache/ts_factor_panel_20221201_20261031.pkl.vintage
- data/backtest/cache/stk_factor_panel.pkl
- data/factors/raw/
- data/factors/stk_factor/

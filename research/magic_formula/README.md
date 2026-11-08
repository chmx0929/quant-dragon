# 神奇公式（Magic Formula）A 股回测

> **状态：研究归档，结论为否证。不参与生产。**

## 方法

Greenblatt 原版的 A 股近似：

```
ROIC   = operate_profit / (total_assets - money_cap)
EV     = total_mv(万元) × 10000 + total_liab - money_cap
EV/EBIT = EV / operate_profit        （无折旧摊销数据，用营业利润代理 EBIT）
```

- 过滤：ROIC ∈ [−50%, 100%]、EV/EBIT ∈ (0, 100]、营业利润 > 0；
- 排序：ROIC 降序 + EV/EBIT 升序，序号相加，取 Top30；
- 调仓：每年 5 月第一个交易日（年报披露后），等权 30 只，持有 1 年；
- 数据：Tushare `income_vip` / `balancesheet_vip` / `daily_basic`；
- 收益：`marketx` 后复权收盘，调仓日收盘买入、下一年调仓日收盘卖出；
- 未扣交易成本。

## 结果（2022-05-05 ~ 2026-05-06）

| 区间 | 收益 |
|---|---:|
| 2022-05 → 2023-05 | **−18.2%** |
| 2023-05 → 2024-05 | **−24.0%** |
| 2024-05 → 2025-05 | **−7.2%** |
| 2025-05 → 2026-05 | **+33.7%** |
| **累计（4 年）** | **−22.9%** |
| 上证同期 | **+35.6%** |
| **超额** | **−58.5pp** |

## 结论

1. **4 年 3 亏 1 赚**，累计 −22.9%，跑输上证 58.5pp；
2. **不能提升线上 A**：周期错配（年度 vs 3 日）+ A 股 2022-2024 价值风格长期跑输；
3. **也不适合独立配置**：作为卫星策略，4 年 3 亏，没有配置价值；
4. 唯一亮点是 2025-05~2026-05 的 +33.7%，但这是单年，不能外推。

## 口径说明

- ROIC 用 `operate_profit / (total_assets - money_cap)`，不是 Greenblatt 原版的
  EBIT/(净营运资本+固定资产)，A 股数据下只能近似；
- EV/EBIT 用营业利润代理 EBIT，缺折旧摊销；
- 年度调仓，未考虑季度财报更新；
- 未扣佣金/滑点（年度调仓，成本影响 < 1pp）。

## 复现

```bash
E:/anaconda3/python.exe research/magic_formula/backtest.py
```

产物：`artifacts/magic_formula_backtest.json`。

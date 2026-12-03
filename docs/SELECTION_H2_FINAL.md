# 最终方案：Top1 / 持有 2 日（2026-11-29）

## 目标

每天最多买 Top1，最长持有 3 天；要求累计收益最大、胜率 > 50%（对比上证）。

## 最终方案

| 项目 | 设置 |
|---|---|
| 模型 | Ridge 回归 |
| 训练标签 | T+1 开盘 → T+3 开盘，相对上证超额（持有 2 日） |
| 特征 | 18 个 v5 生产兼容特征 |
| 选股 | 每日预测分最高 1 只 |
| 过滤 | 预测超额 > 0 才买 |
| 持仓 | 最多 1 只 |
| 持有 | 2 个交易日，第 3 日开盘卖出 |
| 止损 | 不设 |
| 成本 | 含交易费用 |

## 回测结果

2025-01 ~ 2026-11，连续 walk-forward 模拟：

| 指标 | 数值 |
|---|---:|
| 累计收益率 | **+178.02%** |
| 最大回撤 | **-36.37%** |
| 交易笔数 | 143 |
| 原始胜率 | 48.95% |
| **相对上证胜率** | **51.70%** |
| 平均单笔超额 | +1.195% |

累计收益率来自连续资金曲线模拟，包含费用，最大 1 仓，持有 2 日，不设止损。

## 分折情况

同一方案分折模拟：

| 区间 | 累计 | 相对上证胜率 |
|---|---:|---:|
| 2025H1 | +57.82% | 50.0% |
| 2025H2 | +15.54% | 50.0% |
| 2026 | +22.80% | 45.5% |

重要：2026 单折相对上证胜率低于 50%；整体 51.7% 是连续模拟合并结果。  
这不是一个在所有子区间都稳定 >50% 的方案。

## 为什么选它

在测试过的 Top1 / 持有 1~3 日 / 多模型 / 多过滤组合中：

- 累计最高且整体相对上证胜率 >50% 的是：
  - Ridge + 持有 2 日 + 预测分 >0
- 分段累计都为正
- 但 2026 单折胜率不足 50%
- 回撤较大，-36.37%

## 线上改动

1. 模型
   - data/models/excess_ridge_prod.joblib = h2 Ridge
   - 备份：
     - excess_ridge_prod.before_h2_20261129.joblib（v5 LGBM）
     - excess_ridge_prod.before_lgbm_v5_20261129.joblib（sel3 Ridge）
2. 约束
   - MAX_POS = 1
   - SHORT_HOLD_DAYS = 2
   - DAILY_TOP_N = 1
3. 展示
   - 量化看盘只展示 Top1 卡片
   - 模型 Top1 预测超额 <=0 时不展示
4. 测试
   - selftest 1199/1199
   - pytest 通过
   - smoke 通过

## 回滚

模型：

    copy data/models/excess_ridge_prod.before_h2_20261129.joblib
         data/models/excess_ridge_prod.joblib

策略约束回滚：

- config/strategy.py 的 MAX_POS、SHORT_HOLD_DAYS
- config/quant_system.toml 的 hold_days

## 重要风险

- 51.7% 相对上证胜率只比 50% 高 1.7 个百分点，统计上很脆弱。
- 2026 单折胜率 45.5%，不是全区间稳定。
- 最大回撤 -36.37%。
- 该结果是历史模拟，不保证未来收益。
- 止损保持不设。

## 产物

- research/selection_lab/final_h2_validation.py
- research/selection_lab/h2_filter_sweep.py
- research/selection_lab/h2_filter_sweep.json
- data/models/selection_ridge_h2.joblib

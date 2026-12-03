# 胜率最大方案：Top1 / 持有 1 日（2026-11-29）

## 约束

- 每天最多买 Top1
- 最长持有 3 天
- 实际持有 1 天
- 最多 1 仓
- 不设止损

## 方案

| 项目 | 设置 |
|---|---|
| 模型 | LGBM 回归 |
| 标签 | T+1 开盘 → T+2 开盘，相对上证超额（持有 1 日） |
| 特征 | 18 个 v5 生产兼容特征 |
| 选股 | 预测分最高 1 只 |
| 过滤 1 | 预测超额 > 0 |
| 过滤 2 | 上证当日涨幅 > 0.5% |
| 过滤 3 | 市场宽度 > 55% |
| 持仓 | 最多 1 只 |
| 持有 | 1 个交易日，第 2 日开盘卖出 |
| 止损 | 不设 |
| 成本 | 含交易费用 |

## 回测结果

2025-01 ~ 2026-11，连续 walk-forward：

| 指标 | 数值 |
|---|---:|
| 相对上证胜率 | **61.3%** |
| 绝对胜率 | 52.5% |
| 交易笔数 | 80 |
| 累计收益率 | **+68.33%** |
| 最大回撤 | -21.02% |
| 平均单笔超额 | +1.005% |

## 分折

| 区间 | 笔数 | 累计 | 相对上证胜率 |
|---|---:|---:|---:|
| 2025H1 | 19 | +32.62% | 63.2% |
| 2025H2 | 22 | +6.63% | 54.5% |
| 2026 | 39 | +19.01% | 64.1% |

三折相对上证胜率都 >50%。

## 为什么是它

在 Top1 / 最长持有 3 天 / 多模型 / 多过滤条件下：

- 相对上证胜率最高：61.3%
- 绝对胜率也 >50%：52.5%
- 三折都 >50%
- 累计 +68.33%，回撤 -21.02%
- 深度时序模型（LSTM/GRU/CNN/Transformer）本轮最高只有 49.6% 相对胜率，未超过它

## 线上改动

1. 模型
   - data/models/excess_ridge_prod.joblib = winmax LGBM h1
   - 备份：
     - excess_ridge_prod.before_winmax_20261129.joblib（h2 Ridge）
     - excess_ridge_prod.before_h2_20261129.joblib（v5 LGBM）
     - excess_ridge_prod.before_lgbm_v5_20261129.joblib（sel3 Ridge）
2. 约束
   - MAX_POS = 1
   - SHORT_HOLD_DAYS = 1
   - DAILY_TOP_N = 1
3. 市场过滤
   - 模型 bundle 内 filter：score_min=0, idx_min=0.5, breadth_min=0.55
   - quant/excess_ridge.sort_rows 在过滤不通过时返回空
   - scripts/build_playbook._index_env 增加 breadth
4. range 闸门
   - RANGE_SKIP_BUY = False
   - 改由模型的 idx/breadth 过滤替代
5. 展示
   - 量化看盘只展示 Top1

## 验证

- selftest 1199/1199
- pytest 通过
- smoke 通过
- engine.pick --date 20261127 正常
- 20261127 实际产出 1 只：600691.SH 潞化科技
- 市场过滤已验证：
  - idx +0.2% -> 0
  - breadth 0.4 -> 0
  - idx +1.0% + breadth 0.6 -> 排序正常

## 回滚

模型：

    copy data/models/excess_ridge_prod.before_winmax_20261129.joblib
         data/models/excess_ridge_prod.joblib

策略：

- config/strategy.py: MAX_POS、SHORT_HOLD_DAYS、RANGE_SKIP_BUY
- config/quant_system.toml: hold_days、skip_range_regime
- scripts/export_quantbox_schemes.py: Top1 展示

## 风险

- 只有 80 笔交易，61.3% 的样本很小。
- 过滤条件是历史搜索出来的，存在过拟合风险。
- 61.3% 只比 50% 高 11.3 个百分点，但对 80 笔样本的 95% 区间仍然较宽。
- 不保证未来胜率。
- 深度模型没有胜出。

## 产物

- research/selection_lab/top1_winmax.py
- research/selection_lab/top1_winmax.json
- research/selection_lab/final_winmax_validation.py
- research/selection_lab/winmax_validation.json
- research/selection_lab/deep_sequence_sweep.py
- research/selection_lab/deep_sweep_results.json
- data/models/selection_winmax_lgbm_h1.joblib

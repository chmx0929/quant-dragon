# Selection v5 生产替换（2026-11-29）

## 结论

v5 生产兼容特征 + LGBM Top3，三折 walk-forward：

| 方案 | n | 平均超额 | 胜率 | t |
|---|---:|---:|---:|---:|
| LGBM Top3 | 1,350 | +0.354% | 44.6% | **2.42** |
| 规则+LGBM Top3 | 1,350 | +0.326% | 45.7% | 2.20 |
| LGBM Top1 | 455 | +0.488% | 45.3% | 1.75 |

三折均正：

- 2025H1 LGBM Top3 +0.080%
- 2025H2 LGBM Top3 +0.670%
- 2026 LGBM Top3 +0.312%

## 生产特征

v5 使用 18 个可在 low_absorb 当日构造的特征：

- dist20
- ma20_abs
- lnamt
- vr
- pct
- mom3
- ret5
- close_pos
- heat
- rel_pct
- turnover
- lncirc
- atr_pct
- gap
- idx_pct
- regime_up
- regime_down
- c3_rank

没有使用 streak、题材聚合或行业快照，避免线上/训练口径不一致。

## 线上改动

1. scripts/low_absorb.py
   - 候选 metrics 增加 mom3 / ret5 / close_pos / gap / rel_pct。
2. quant/excess_ridge.py
   - 支持 v5 特征。
3. data/models/excess_ridge_prod.joblib
   - 已替换为 v5 LGBM。
   - 旧模型备份：excess_ridge_prod.before_lgbm_v5_20261129.joblib
4. scripts/export_quantbox_schemes.py
   - 没有 action.orders 时，卡片也按 v5 模型排序；
   - 模型 Top1 预测超额 <=0 时，卡片不展示（选择过滤，不是止损/仓位）。
5. scripts/daily_panorama.py
   - 检测到 v5 模型时跳过 sel3 Ridge 自动重训，避免覆盖。

## 验证

- selftest.py 1199/1199
- pytest 通过
- smoke.py 通过
- engine.pick --date 20261127 正常
- excess_ridge.sort_rows 正常
- export_quantbox_schemes 正常

## 回滚

复制：

    data/models/excess_ridge_prod.before_lgbm_v5_20261129.joblib
    -> data/models/excess_ridge_prod.joblib

代码回滚：

- scripts/low_absorb.py 新增字段可保留（不影响旧模型）
- quant/excess_ridge.py 新增特征可保留
- scripts/export_quantbox_schemes.py 卡片排序/负分过滤可回退
- scripts/daily_panorama.py v5 跳过逻辑可回退

## 注意

- v5 是 T+3 超额选股模型，不保证盈利。
- 仍是研究/执行候选，不是收益承诺。
- 未改止损/仓位。
- 2026 单折 t 约 1.36；pooled t=2.42 是三折合并结果。

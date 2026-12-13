# llm_deep_v4 - 5-seed preregistered deep ensemble with Tushare VIP flow features

> 已结项的历史试验。文中的生产与计划仅指当时，旧源码名称只供查证。[退役范围与版本](../../LESSONS.md)。

## 状态
FAILED, not a candidate.

5-seed rank ensemble: n=82, relative-SSE win=52.4%, target >61.3%.
Folds: 2025H1 25.0% / 2025H2 69.6% / 2026 56.4%.

## 预注册
PREREGISTERED.json 在训练/评估前写入。固定配置：
- seed h1 blend = 0.5*reg + 0.5*(2*prob-1)
- daily cross-sectional rank, average over seeds 7..11
- Top1/day, hold 1
- gate_baseline (idx_pct>0.5 and breadth>0.55)
- no extra filter, no score threshold, no seed selection

## 新特征
source: research/selection_lab/newdata/flow_features.pkl

11 daily static features: dc_net_rate, main_rate, dc_elg, dc_lg, dc_sm, top_net_rate, inst_net, hk_ratio, mg_rzrqye, top_flag, flow_missing.

Missing: cross-sectional rank 0.5 neutral + missing indicator; T-day close known; no future data.
Sequences: existing 20-day price sequence; static branch concatenated.

## 数据
panel_v4: 1187 days x 2217 codes x 23 static features (12 original + 11 flow).
Folds: 2025H1 / 2025H2 / 2026 walk-forward.

## 原始记录

配置和结果见本目录的 `PREREGISTERED.json` 与 `results.json`。

## 结果
seed 7: n82 win50.0 cum-0.31 mdd22.72
seed 8: n82 win45.1 cum-1.36 mdd23.20
seed 9: n82 win48.8 cum+1.35 mdd21.12
seed 10: n82 win43.9 cum+43.35 mdd20.16
seed 11: n82 win46.3 cum+4.95 mdd27.51
ensemble: n82 win52.4 cum+44.78 mdd22.37

## 结论
Flow features raised seed mean to about 46.8% and ensemble to 52.4%, still far below 61.3%; 2025H1 only 25.0%.
No production change, no deployment.

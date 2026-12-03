# llm_deep_v5 - incremental preregistered 5-seed deep ensemble

Status: FAILED. Not a candidate.

5-seed rank ensemble: n=82, ex_win=45.1%, target >61.3%. Fold floor 45% also failed (2025H1=30.0%).

## Pre-registration
PREREGISTERED_V5.json was written before evaluation. Config is identical to v4:
- per-seed h1 blend = 0.5*reg + 0.5*(2*prob-1)
- daily cross-sectional rank, mean over seeds 7..11
- Top1/day, hold 1
- gate_baseline (idx_pct>0.5 and breadth>0.55)
- no extra filter, no score threshold, no seed selection
- pass: n>=80, ex_win>61.3, every fold ex_win>=45

## Incremental features over panel_v4
Tech (stock/day): cyq_winner, cyq_cost_ratio, cyq_spread, macd_norm, rsi6, rsi12, kdj_j, cci, boll_pos, hsgt_net, hsgt_rank.
Daily (broadcast): llm_day, major_policy, major_pos, major_strong, cctv_policy.
Missing indicators: tech_missing, daily_missing.

All T-day close; no future. Stock features cross-sectional rank 0..1; missing neutral 0.5; daily fixed transforms; missing flag.

## Data
panel_v5: 1187 days x 2217 codes x 41 static features (23 from v4 + 18 from v5).
Folds: 2025H1 / 2025H2 / 2026 walk-forward.

## Reproduce
E:/anaconda3/python.exe research/selection_lab/llm_deep_v5/build_panel_v5.py
for seed 7..11: train_v5.py --seed $seed (OMP_NUM_THREADS=2)
E:/anaconda3/python.exe research/selection_lab/llm_deep_v5/eval_v5.py

## Results
seed 7: n82 win39.0 cum-15.29 mdd28.28
seed 8: n81 win43.2 cum+0.96 mdd21.08
seed 9: n82 win45.1 cum+2.84 mdd27.86
seed 10: n82 win41.5 cum-7.32 mdd16.81
seed 11: n82 win48.8 cum+44.60 mdd15.33
ensemble: n82 win45.1 cum+19.51 mdd16.92
folds: 2025H1 n20 30.0; 2025H2 n23 47.8; 2026 n39 51.3

## Verdict
FAILED. Adding tech/LLM/news/CCTV features made the ensemble worse than v4 (52.4%), and 2025H1 collapsed to 30.0%.
No second test-set tuning performed. No production change.

## Files
build_panel_v5.py, train_v5.py, eval_v5.py, PREREGISTERED_V5.json, panel_v5.pkl, preds_s7..s11.pkl, results.json
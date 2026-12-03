#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Train production selection LGBM (v5 compatible features)."""
from __future__ import annotations
import json, pickle
from pathlib import Path
import pandas as pd
from lightgbm import LGBMRegressor

ROOT = Path(__file__).resolve().parents[2]
ROWS = ROOT / "research" / "selection_lab" / "rows_prod.pkl"
OUT = ROOT / "data" / "models" / "selection_lgbm_v5.joblib"
FEATS = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos",
         "heat", "rel_pct", "turnover", "lncirc", "atr_pct", "gap",
         "idx_pct", "regime_up", "regime_down", "c3_rank"]


def main():
    obj = pickle.loads(ROWS.read_bytes())
    rows = [r for d in sorted(obj["rows"]) for r in obj["rows"][d]]
    df = pd.DataFrame(rows)
    df["signal_date"] = df["signal_date"].astype(str)
    X = df[FEATS].astype(float).values
    y = df["excess"].astype(float).values
    m = LGBMRegressor(n_estimators=300, learning_rate=0.025, num_leaves=15, min_child_samples=50,
                      reg_lambda=10.0, subsample=0.8, colsample_bytree=0.8, random_state=7,
                      n_jobs=2, verbosity=-1).fit(X, y)
    import joblib
    joblib.dump({"model": m, "features": FEATS,
                 "trained_through": str(df.signal_date.max()),
                 "n_samples": int(len(df)),
                 "target": "stock(T+1 open→T+3 open) − SSE同期",
                 "label": "pre_close_bridged_total_return",
                 "feature_spec": "v5 production-compatible; no stop/position",
                 "validation": {"fold_pooled_top3_t": 2.42, "fold_pooled_top3_mean_pct": 0.354}},
                OUT)
    print(json.dumps({"out": str(OUT), "rows": len(df), "through": str(df.signal_date.max()),
                      "features": FEATS}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

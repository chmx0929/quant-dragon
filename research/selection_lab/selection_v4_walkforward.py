#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selection v4: expanding walk-forward across 2025H1/H2 and 2026."""
from __future__ import annotations

import json
import math
import pickle
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent
ROWS = OUT / "rows_prod.pkl"
META = Path(r"E:/quant-dragon/data/backtest/cache/pit_stock_meta.pkl")
FOLDS = [
    ("2025H1", "20241231", "20250101", "20250630"),
    ("2025H2", "20250630", "20250701", "20251231"),
    ("2026", "20251231", "20260101", "20261127"),
]
SEEDS = (7, 11, 23)


def metrics(x):
    x = np.asarray([v for v in x if v is not None and math.isfinite(float(v))], dtype=float)
    if not len(x): return {"n": 0}
    mu = float(x.mean()); sd = float(x.std(ddof=1)) if len(x) > 1 else 0.0
    return {"n": int(len(x)), "mean_pct": round(mu * 100, 3),
            "hit_pct": round(float((x > 0).mean()) * 100, 1),
            "sum_pct": round(float(x.sum()) * 100, 1),
            "t": round(mu / (sd / math.sqrt(len(x))), 2) if len(x) > 1 and sd > 0 else None}


def top_picks(df, col, k=1):
    picks = []
    for _, g in df.groupby("signal_date"):
        picks.extend(g.sort_values(col, ascending=False).head(k).to_dict("records"))
    return pd.DataFrame(picks)


def build(df):
    try:
        meta = pickle.loads(META.read_bytes()).get("stocks") or {}
        ind = {c: (v or {}).get("industry") or "未知" for c, v in meta.items()}
    except Exception:
        ind = {}
    df["industry"] = df["code"].map(ind).fillna("未知")
    grp = df.groupby(["signal_date", "theme"])
    df["theme_n"] = grp["code"].transform("size")
    for c in ("pct", "vr", "atr_pct", "mom3", "ret5", "close_pos"):
        df["theme_med_" + c] = grp[c].transform("median")
    df["theme_rel_pct"] = df["pct"] - df["theme_med_pct"]
    ig = df.groupby(["signal_date", "industry"])
    df["ind_n"] = ig["code"].transform("size")
    df["ind_med_pct"] = ig["pct"].transform("median")
    df["ind_rel_pct"] = df["pct"] - df["ind_med_pct"]
    return df


def main():
    obj = pickle.loads(ROWS.read_bytes())
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
    df = build(df)
    base = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos",
            "heat", "streak", "rel_pct", "turnover", "lncirc", "atr_pct", "gap",
            "idx_pct", "regime_up", "regime_down", "c3_rank"]
    agg = base + ["theme_n", "theme_med_pct", "theme_med_vr", "theme_med_atr_pct",
                  "theme_med_mom3", "theme_med_ret5", "theme_med_close_pos", "theme_rel_pct",
                  "ind_n", "ind_med_pct", "ind_rel_pct"]
    agg = [f for f in agg if f in df.columns]
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from lightgbm import LGBMRegressor

    out = {"features": agg, "folds": [], "pooled": {}}
    pooled = {}
    for fname, train_end, test_start, test_end in FOLDS:
        tr = df[df.signal_date <= train_end].copy()
        te = df[(df.signal_date >= test_start) & (df.signal_date <= test_end)].copy().reset_index(drop=True)
        if tr.empty or te.empty:
            continue
        Xtr = tr[agg].astype(float).values; y = tr["excess"].values
        Xte = te[agg].astype(float).values
        ridge = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=200.0)).fit(Xtr, y)
        te["ridge"] = ridge.predict(Xte)
        preds = []
        for seed in SEEDS:
            m = LGBMRegressor(n_estimators=300, learning_rate=0.025, num_leaves=15, min_child_samples=50,
                              reg_lambda=10.0, subsample=0.8, colsample_bytree=0.8, random_state=seed,
                              n_jobs=2, verbosity=-1).fit(Xtr, y)
            preds.append(m.predict(Xte))
        te["lgbm"] = np.mean(preds, axis=0)
        te["rule"] = te["c3_rank"].astype(float)
        te["ens"] = te[["ridge", "lgbm"]].rank(pct=True).mean(axis=1)
        te["blend"] = te[["c3_rank", "lgbm"]].rank(pct=True).mean(axis=1)
        fold = {"name": fname, "train": [str(tr.signal_date.min()), str(tr.signal_date.max())],
                "test": [str(te.signal_date.min()), str(te.signal_date.max())],
                "rows": int(len(te)), "days": int(te.signal_date.nunique()), "models": {}}
        for name in ("rule", "ridge", "lgbm", "ens", "blend"):
            for k in (1, 3):
                p = top_picks(te, name, k)
                mm = metrics(p["excess"].values)
                fold["models"][f"{name}_top{k}"] = mm
                pooled.setdefault(f"{name}_top{k}", []).extend(p["excess"].tolist())
        out["folds"].append(fold)
    for k, v in pooled.items():
        out["pooled"][k] = metrics(v)
    (OUT / "selection_v4_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

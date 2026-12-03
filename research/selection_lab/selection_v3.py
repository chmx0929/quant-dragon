#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selection v3: theme/industry aggregate features + LGBM/ridge/ensemble."""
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
TRAIN_END = "20251231"


def metrics(x):
    x = np.asarray([v for v in x if v is not None and math.isfinite(float(v))], dtype=float)
    if not len(x): return {"n": 0}
    mu = float(x.mean()); sd = float(x.std(ddof=1)) if len(x) > 1 else 0.0
    return {"n": int(len(x)), "mean_pct": round(mu * 100, 3),
            "hit_pct": round(float((x > 0).mean()) * 100, 1),
            "sum_pct": round(float(x.sum()) * 100, 1),
            "t": round(mu / (sd / math.sqrt(len(x))), 2) if len(x) > 1 and sd > 0 else None}


def eval_score(df, col, k=1, one_theme=False, name=""):
    picks = []
    for _, g in df.groupby("signal_date"):
        if one_theme:
            g = g.sort_values(col, ascending=False).drop_duplicates("theme")
        picks.extend(g.sort_values(col, ascending=False).head(k).to_dict("records"))
    p = pd.DataFrame(picks)
    return {"name": name, "k": k, "one_theme": one_theme, "days": int(p.signal_date.nunique()) if len(p) else 0,
            **metrics(p["excess"].values)}


def main():
    obj = pickle.loads(ROWS.read_bytes())
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
    # industry map (current snapshot, not PIT; only used as a feature)
    try:
        meta = pickle.loads(META.read_bytes()).get("stocks") or {}
        ind = {c: (v or {}).get("industry") or "未知" for c, v in meta.items()}
    except Exception:
        ind = {}
    df["industry"] = df["code"].map(ind).fillna("未知")
    # theme aggregates at T, only from rows available that day
    grp = df.groupby(["signal_date", "theme"])
    df["theme_n"] = grp["code"].transform("size")
    for c in ("pct", "vr", "atr_pct", "mom3", "ret5", "close_pos"):
        df["theme_med_" + c] = grp[c].transform("median")
    df["theme_rel_pct"] = df["pct"] - df["theme_med_pct"]
    ig = df.groupby(["signal_date", "industry"])
    df["ind_n"] = ig["code"].transform("size")
    df["ind_med_pct"] = ig["pct"].transform("median")
    df["ind_rel_pct"] = df["pct"] - df["ind_med_pct"]
    df["theme_heat"] = df["heat"]
    full = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos",
            "heat", "streak", "rel_pct", "turnover", "lncirc", "atr_pct", "gap",
            "idx_pct", "regime_up", "regime_down", "c3_rank",
            "theme_n", "theme_med_pct", "theme_med_vr", "theme_med_atr_pct",
            "theme_med_mom3", "theme_med_ret5", "theme_med_close_pos", "theme_rel_pct",
            "ind_n", "ind_med_pct", "ind_rel_pct"]
    full = [f for f in full if f in df.columns]
    train = df[df.signal_date <= TRAIN_END].copy()
    test = df[df.signal_date >= "20260101"].copy().reset_index(drop=True)
    print("rows", len(df), "train", len(train), "test", len(test), "features", len(full))
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from lightgbm import LGBMRegressor
    Xtr = train[full].astype(float).values; ytr = train["excess"].values
    Xte = test[full].astype(float).values
    ridge = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=200.0)).fit(Xtr, ytr)
    lgb = LGBMRegressor(n_estimators=300, learning_rate=0.025, num_leaves=15, min_child_samples=50,
                        reg_lambda=10.0, subsample=0.8, colsample_bytree=0.8, random_state=7,
                        n_jobs=2, verbosity=-1).fit(Xtr, ytr)
    test["ridge"] = ridge.predict(Xte)
    test["lgbm"] = lgb.predict(Xte)
    # rank-average ensemble
    test["ens"] = test[["ridge", "lgbm"]].rank(pct=True).mean(axis=1)
    results = []
    for name in ("c3_rank", "ridge", "lgbm", "ens"):
        for k in (1, 3):
            results.append(eval_score(test, name, k=k, name=name))
            results.append(eval_score(test, name, k=k, one_theme=True, name=name))
    out = {"rows": len(df), "train": [str(train.signal_date.min()), str(train.signal_date.max())],
           "test": [str(test.signal_date.min()), str(test.signal_date.max())],
           "features": full, "results": results,
           "note": "T+3 excess; theme/industry aggregates from T; current industry snapshot; no stop/position"}
    (OUT / "selection_v3_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=2))
    imp = sorted(zip(full, lgb.feature_importances_), key=lambda x: -x[1])
    print("importance", [(a, int(b)) for a, b in imp[:20]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

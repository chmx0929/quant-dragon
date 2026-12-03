#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Selection-v2: Ridge/LGBM/classifier vs rule on 2024-2025 -> 2026 OOS."""
from __future__ import annotations

import json
import math
import pickle
import statistics
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent
ROWS = OUT / "rows_prod.pkl"
TRAIN_END = "20251231"
TEST_START = "20260101"


def metrics(x):
    x = np.asarray([v for v in x if v is not None and math.isfinite(float(v))], dtype=float)
    if not len(x):
        return {"n": 0}
    mu = float(x.mean()); sd = float(x.std(ddof=1)) if len(x) > 1 else 0.0
    return {"n": int(len(x)), "mean_pct": round(mu * 100, 3),
            "hit_pct": round(float((x > 0).mean()) * 100, 1),
            "sum_pct": round(float(x.sum()) * 100, 1),
            "median_pct": round(float(np.median(x)) * 100, 3),
            "t": round(mu / (sd / math.sqrt(len(x))), 2) if len(x) > 1 and sd > 0 else None}


def evaluate(df, score_col, k=1, eligible=None, name=""):
    d = df.sort_values("signal_date")
    if eligible is not None:
        d = d[eligible(d)]
    picks = []
    for _, g in d.groupby("signal_date"):
        picks.extend(g.sort_values(score_col, ascending=False).head(k).to_dict("records"))
    p = pd.DataFrame(picks)
    if p.empty:
        return {"name": name, "k": k, "days": 0, "picks": 0, "n": 0}
    return {"name": name, "k": k, "days": int(p["signal_date"].nunique()),
            "picks": int(len(p)), **metrics(p["excess"].values)}


def main():
    obj = pickle.loads(ROWS.read_bytes())
    df = pd.DataFrame([r for day in sorted(obj["rows"]) for r in obj["rows"][day]])
    df["signal_date"] = df["signal_date"].astype(str)
    feats = list(obj["features"])
    df = df.sort_values("signal_date").reset_index(drop=True)
    train = df[df.signal_date <= TRAIN_END].copy()
    test = df[df.signal_date >= TEST_START].copy().reset_index(drop=True)
    print("rows", len(df), "train", len(train), "test", len(test), "feats", feats)
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from lightgbm import LGBMRegressor, LGBMClassifier

    Xtr = train[feats].astype(float).values
    ytr = train["excess"].astype(float).values
    Xte = test[feats].astype(float).values
    ridge = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(), Ridge(alpha=100.0))
    ridge.fit(Xtr, ytr)
    lgb = LGBMRegressor(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=40,
                        reg_lambda=5.0, subsample=0.8, colsample_bytree=0.8, random_state=7,
                        n_jobs=2, verbosity=-1)
    lgb.fit(Xtr, ytr)
    clf = LGBMClassifier(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=40,
                         reg_lambda=5.0, subsample=0.8, colsample_bytree=0.8, random_state=7,
                         n_jobs=2, verbosity=-1)
    clf.fit(Xtr, (ytr > 0).astype(int))
    rank_y = train.groupby("signal_date")["excess"].rank(pct=True).values
    ranker = LGBMRegressor(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=40,
                           reg_lambda=5.0, subsample=0.8, colsample_bytree=0.8, random_state=7,
                           n_jobs=2, verbosity=-1)
    ranker.fit(Xtr, rank_y)
    test["rule"] = test["c3_rank"].astype(float)
    test["ridge"] = ridge.predict(Xte)
    test["lgbm"] = lgb.predict(Xte)
    test["clf"] = clf.predict_proba(Xte)[:, 1]
    test["ranker"] = ranker.predict(Xte)
    print("score std", {c: round(float(test[c].std()), 4) for c in ("rule", "ridge", "lgbm", "clf", "ranker")})
    q80 = {f: float(train[f].quantile(0.8)) for f in ("atr_pct", "pct", "turnover")}
    q90 = {f: float(train[f].quantile(0.9)) for f in ("atr_pct", "pct")}
    results = []
    for name in ("rule", "ridge", "lgbm", "clf", "ranker"):
        for k in (1, 3):
            results.append(evaluate(test, name, k=k, name=name))
    for name in ("rule", "ridge", "lgbm", "clf"):
        for k in (1, 3):
            eligible = lambda d: (d["atr_pct"] <= q80["atr_pct"]) & (d["pct"] <= q90["pct"]) & (d["turnover"] <= q80["turnover"])
            results.append(evaluate(test, name, k=k, eligible=eligible, name=name + "_filter"))
    ics = {}
    for name in ("rule", "ridge", "lgbm", "clf", "ranker"):
        vals = []
        for _, g in test.groupby("signal_date"):
            if len(g) >= 5 and g[name].nunique() > 1:
                vals.append(float(g[name].corr(g["excess"], method="spearman")))
        ics[name] = {"n_days": len(vals), "mean_ic": round(float(np.mean(vals)), 4) if vals else None,
                     "ic_t": round(float(np.mean(vals) / (np.std(vals, ddof=1) / math.sqrt(len(vals)))), 2)
                     if len(vals) > 1 and np.std(vals, ddof=1) > 0 else None}
    out = {"rows": len(df), "train": [str(train.signal_date.min()), str(train.signal_date.max())],
           "test": [str(test.signal_date.min()), str(test.signal_date.max())],
           "filters": {"q80": q80, "q90": q90}, "ic": ics, "results": results,
           "note": "T+3 open-to-open excess; top-k by score; no stop/position constraints"}
    (OUT / "selection_v2_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ic": ics, "results": results}, ensure_ascii=False, indent=2))
    imp = sorted(zip(feats, lgb.feature_importances_), key=lambda x: -x[1])
    print("importance", [(a, int(b)) for a, b in imp])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复盘 20261127 信号日的候选打分（新模型），并看它们 11-30 的实际表现。"""
from __future__ import annotations
import pickle, sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
sys.path.insert(0, ".")
from quant.excess_ridge import _load, _c3_rank  # noqa: E402

rows_pkl = pickle.loads((ROOT / "research/selection_lab/rows_prod.pkl").read_bytes())
days = [str(x) for x in rows_pkl["days"]]
target = "20261127"
idx = days.index(target)
_key = next(k for k in rows_pkl["rows"] if days[int(k)] == target)
rows = rows_pkl["rows"][_key]
print("candidates:", len(rows))

from datahub.realtime import fetch_quotes
codes = [r["code"] for r in rows]
q, _ = fetch_quotes(codes)

b = _load()
model, feats = b["model"], b["features"]
print("features:", feats)

X = []
for r in rows:
    cm = r
    a20 = r.get("lnamt")
    vals = {
        "dist20": float(r.get("dist20") or 0), "ma20_abs": abs(float(r.get("dist20") or 0)),
        "lnamt": float(r.get("lnamt") or 0), "vr": float(r.get("vr") or 0),
        "pct": float(r.get("pct") or 0), "heat": float(r.get("heat") or 0),
        "turnover": float(r.get("turnover") or 0), "lncirc": float(r.get("lncirc") or 0),
        "atr_pct": float(r.get("atr_pct") or 0), "idx_pct": float(r.get("idx_pct") or 0),
        "regime_up": float(r.get("regime_up") or 0), "regime_down": float(r.get("regime_down") or 0),
        "c3_rank": float(r.get("c3_rank") or 0),
        "lg": float(r.get("lg") or np.nan), "lg_days": float(r.get("lg_days") or np.nan),
        "roe": float(r.get("roe") or np.nan),
    }
    X.append([vals[f] for f in feats])
sc = model.predict(np.array(X, dtype=float))
out = []
for r, s in zip(rows, sc):
    c = r["code"]
    qq = q.get(c) or {}
    out.append({"code": c, "theme": r.get("theme"), "score": round(float(s)*100, 3),
                "fri_pct": round(float(r.get("pct") or 0), 2),
                "dist20": round(float(r.get("dist20") or 0), 2),
                "vr": round(float(r.get("vr") or 0), 2),
                "lg": round(float(r.get("lg") or 0), 4),
                "roe": round(float(r.get("roe") or 0), 2),
                "today_pct": qq.get("pct_chg")})
out.sort(key=lambda x: -x["score"])
for o in out[:8]:
    print(o)
print("...")
print("picked(top1 by score):", out[0])
print("mean today pct of all candidates:", round(float(np.mean([o["today_pct"] for o in out if o["today_pct"] is not None])), 2))

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 4: add moneyflow features (lg/elg/lg5/elg5) to the winmax baseline and retrain.

Same protocol/filters as top1_winmax; only the feature set changes (V5 → V6).
If flow carries orthogonal information, V6 should lift excess win rate at n≥80
without adding new filter knobs (no extra search surface).

Output: research/selection_lab/beat_winmax_flow.json
"""
from __future__ import annotations

import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_flow.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def load_flow():
    cands = []
    for p in (ROOT / "data" / "alt").glob("flow_*.pkl"):
        m = re.fullmatch(r"flow_(\d{8})-(\d{8})\.pkl", p.name)
        if m:
            cands.append((m.group(2), m.group(1), p))
    if not cands:
        raise SystemExit("no flow panel")
    end = max(c[0] for c in cands)
    path = min((c for c in cands if c[0] == end), key=lambda c: c[1])[2]
    return pickle.loads(path.read_bytes()), path.name


def main() -> int:
    obj = pickle.loads(ROWS.read_bytes())
    days = list(obj["days"])
    di = {d: i for i, d in enumerate(days)}
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
    mkt = pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}
    flow, fname = load_flow()
    fdays = sorted(flow)

    def fvals(sd, code):
        prev = [d for d in fdays if d <= sd][-6:]
        if not prev:
            return (np.nan,) * 4
        cur = (flow.get(prev[-1]) or {}).get(code) or {}
        lg = float(cur.get("lg")) if cur.get("lg") is not None else np.nan
        elg = float(cur.get("elg")) if cur.get("elg") is not None else np.nan
        lgs = [float(((flow.get(d) or {}).get(code) or {}).get("lg") or np.nan) for d in prev]
        elgs = [float(((flow.get(d) or {}).get(code) or {}).get("elg") or np.nan) for d in prev]
        lg5 = float(np.nanmean(lgs)) if lgs else np.nan
        elg5 = float(np.nanmean(elgs)) if elgs else np.nan
        return lg, elg, lg5, elg5

    def ex1sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i + 1], days[i + 2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)
    fv = [fvals(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["lg"] = [x[0] for x in fv]
    df["elg"] = [x[1] for x in fv]
    df["lg5"] = [x[2] for x in fv]
    df["elg5"] = [x[3] for x in fv]
    print(f"[flow] {fname}; coverage lg={df.lg.notna().mean():.2%}")

    V6 = V5 + ["lg", "elg", "lg5", "elg5"]
    results = []
    for tag, feats in (("V5", V5), ("V6+flow", V6)):
        sig = {}
        for fname_f, tr_end, ts, te in FOLDS:
            tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
            te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
            m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                              min_child_samples=50, reg_lambda=10, subsample=.8,
                              colsample_bytree=.8, random_state=7, n_jobs=2, verbosity=-1)
            m.fit(tr[feats].astype(float).values, tr["ex1"].astype(float).values)
            te_df["score"] = m.predict(te_df[feats].astype(float).values)
            sub = te_df[(te_df.score > 0) & (te_df.idx_pct > 0.5) & (te_df.breadth > 0.55)]
            for day, g in sub.groupby("signal_date"):
                g = g.sort_values("score", ascending=False).head(1)
                if g.empty:
                    continue
                r = g.iloc[0]
                sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                                 "amount_yuan": float(r.get("amount_yuan") or 0)}]
        out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                                   per_theme=1, stop_pct=0.0, exit_mode="open"))
        rows = []
        for t in out["trades"]:
            ed, xd = str(t.get("entry_date")), str(t.get("exit_date"))
            ex = float(t["exit_price"]) / float(t["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
            rows.append((str(t.get("signal_date")), ex))
        ex = np.array([r[1] for r in rows])
        folds = {}
        for f_, _, ts2, te2 in FOLDS:
            sub = [e for d, e in rows if ts2 <= d <= te2]
            if sub:
                folds[f_] = round(float((np.array(sub) > 0).mean() * 100), 1)
        results.append({"model": tag, "n": len(ex), "signals": len(sig),
                        "ex_win": round(float((ex > 0).mean() * 100), 1),
                        "ex_mean": round(float(ex.mean() * 100), 3),
                        "cum": round(float((1 + ex / 3).prod() - 1) * 100, 2),
                        "per_fold": folds})

    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in results:
        print(f"{r['model']:10s} n={r['n']:3d} ex_win={r['ex_win']:5.1f}% cum={r['cum']:7.2f}% {r['per_fold']}")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

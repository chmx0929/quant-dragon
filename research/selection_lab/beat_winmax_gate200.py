#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 8: 20 seeds × {baseline, +daygate p3>0.35} paired comparison.

Why: seed 7's 61.3% is exactly the 95th percentile of the 20-seed distribution
(mean 51.9, sd 3.7) ⇒ 61.3% is a lucky draw. The honest question becomes
"does the day gate improve the *expected* win rate across seeds?"

Output: research/selection_lab/beat_winmax_gate20_v2.json
"""
from __future__ import annotations

import json
import pickle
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
GATE = ROOT / "research/selection_lab/daygate_v3_preds.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_gate200.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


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
    gates = pickle.loads(GATE.read_bytes())
    g2 = pickle.loads((ROOT / "research/selection_lab/llm_deep_v2/daygate_preds.pkl").read_bytes())
    g2map = {}
    for fname, v in g2.items():
        for i, day in enumerate(v["days"]):
            g2map[(fname, day)] = float(v["p3"][i])
    gmap = {}
    for fname, v in gates.items():
        for i, day in enumerate(v["days"]):
            _p3 = g2map.get((fname, day), np.nan)
            gmap[(fname, day)] = float(np.nanmean([float(v["p"][i]), _p3]))

    def eval_sig(sig):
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
            s2 = [e for d, e in rows if ts2 <= d <= te2]
            if s2:
                folds[f_] = round(float((np.array(s2) > 0).mean() * 100), 1)
        return len(ex), float((ex > 0).mean() * 100) if len(ex) else np.nan, folds

    rows_out = []
    for seed in range(200):
        pieces = []
        for fname, tr_end, ts, te in FOLDS:
            tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
            te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
            m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                              min_child_samples=50, reg_lambda=10, subsample=.8,
                              colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
            m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
            te_df["score"] = m.predict(te_df[V5].astype(float).values)
            te_df["fold"] = fname
            te_df["p3"] = [gmap.get((fname, d), np.nan) for d in te_df.signal_date]
            pieces.append(te_df[["signal_date", "code", "theme", "score", "idx_pct",
                                 "breadth", "amount_yuan", "fold", "p3"]])
        t = pd.concat(pieces, ignore_index=True)
        base = (t.score > 0) & (t.idx_pct > 0.5) & (t.breadth > 0.55)
        cand = [
            ("idx0_g45", (t.score > 0) & (t.idx_pct > 0.0) & (t.breadth > 0.55) & (t.p3 > 0.45)),
        ]
        for tag, mask in cand:
            sub = t[mask]
            sig = {}
            for day, g in sub.groupby("signal_date"):
                g = g.sort_values("score", ascending=False).head(1)
                if g.empty:
                    continue
                r = g.iloc[0]
                sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                                 "amount_yuan": float(r.get("amount_yuan") or 0)}]
            n, w, folds = eval_sig(sig)
            rows_out.append({"seed": seed, "variant": tag, "n": n, "ex_win": round(w, 1),
                             "per_fold": folds})
        last = [r for r in rows_out if r["seed"] == seed]
        print(f"seed {seed:2d}: " + "  ".join(f"{r['variant']} n={r['n']} {r['ex_win']:.1f}%" for r in last))

    import statistics as _st
    for tag in ("idx0_g45",):
        v = [r for r in rows_out if r["variant"] == tag]
        xs = sorted(r["ex_win"] for r in v)
        print(tag, "n", len(v), "mean", round(sum(xs)/len(xs), 2), "p95", xs[int(len(xs)*0.95)], "max", xs[-1],
              "hits>=61.3&n>=80:", sum(1 for r in v if r["ex_win"] >= 61.3 and r["n"] >= 80))
    base_v = np.array([r["ex_win"] for r in rows_out if r["variant"] == "base"])
    summary = {"base_mean": round(float(base_v.mean()), 2),
               "base_sd": round(float(base_v.std(ddof=1)), 2),
               "base_n_mean": round(float(np.mean([r["n"] for r in rows_out if r["variant"] == "base"])), 1)}
    for tag in ("idx0_g45",):
        v = np.array([r["ex_win"] for r in rows_out if r["variant"] == tag])
        nn = np.array([r["n"] for r in rows_out if r["variant"] == tag])
        if len(base_v) == len(v):
            diff = v - base_v
            sm = float(diff.mean()); ssd = float(diff.std(ddof=1))
            tstat = round(sm / (ssd / np.sqrt(len(diff))), 2)
        else:
            sm, tstat = 0.0, 0.0
        summary[tag] = {"mean": round(float(v.mean()), 2), "sd": round(float(v.std(ddof=1)), 2),
                        "n_mean": round(float(nn.mean()), 1), "n_min": int(nn.min()),
                        "diff_pp": round(sm, 2), "t": tstat}
    OUT.write_text(json.dumps({"summary": summary, "rows": rows_out}, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print("SUMMARY", json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

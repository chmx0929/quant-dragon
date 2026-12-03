#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 1: find a filter/gate that beats the winmax baseline (61.3%, n=80).

Harness is the **exact** top1_winmax path (same LGBM/folds/ex1/simulate); the only
addition is the learned day-gate (p1/p2/p3) from llm_deep_v2, applied to signals
before simulate. Every config reports pooled + per-fold excess win so a pooled
number cannot hide a fold collapse.

Output: research/selection_lab/beat_winmax_r1.json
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
GATE = ROOT / "research/selection_lab/llm_deep_v2/daygate_preds.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_r3.json"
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
            ie, ix = idxopen.get(ed), idxopen.get(xd)
            return (x / e - 1) - (ix / ie - 1)
        except (TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)

    gates = pickle.loads(GATE.read_bytes())
    gmap = {}
    for fname, v in gates.items():
        for i, day in enumerate(v["days"]):
            gmap[(fname, day)] = (float(v["p1"][i]), float(v["p2"][i]), float(v["p3"][i]))

    preds = {}
    for fname, tr_end, ts, te in FOLDS:
        tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
        te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
        m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                          min_child_samples=50, reg_lambda=10, subsample=.8,
                          colsample_bytree=.8, random_state=7, n_jobs=2, verbosity=-1)
        m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
        te_df["lgbm"] = m.predict(te_df[V5].astype(float).values)
        te_df["fold"] = fname
        gp = [gmap.get((fname, d), (np.nan,) * 3) for d in te_df.signal_date]
        te_df["p1"] = [x[0] for x in gp]
        te_df["p2"] = [x[1] for x in gp]
        te_df["p3"] = [x[2] for x in gp]
        preds[fname] = te_df

    def run(mask_fn, label, sort_col="lgbm"):
        sig = {}
        for fname, te_df in preds.items():
            sub = te_df[mask_fn(te_df)]
            for day, g in sub.groupby("signal_date"):
                g = g.sort_values(sort_col, ascending=False).head(1)
                if g.empty:
                    continue
                r = g.iloc[0]
                sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                                 "amount_yuan": float(r.get("amount_yuan") or 0)}]
        if not sig:
            return None
        out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000,
                                                   max_positions=1, per_theme=1,
                                                   stop_pct=0.0, exit_mode="open"))
        rows = []
        for t in out["trades"]:
            ed, xd = str(t.get("entry_date")), str(t.get("exit_date"))
            if ed not in idxopen or xd not in idxopen:
                continue
            ex = float(t["exit_price"]) / float(t["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
            rows.append((str(t.get("signal_date")), ex))
        if not rows:
            return None
        ex = np.array([r[1] for r in rows])
        folds = {}
        for fname, _, ts, te in FOLDS:
            sub = [e for d, e in rows if ts <= d <= te]
            if sub:
                folds[fname] = round(float((np.array(sub) > 0).mean() * 100), 1)
        return {"config": label, "signals": len(sig), "n": len(rows),
                "ex_win": round(float((ex > 0).mean() * 100), 1),
                "cum": round(float((1 + ex / 3).prod() - 1) * 100, 2),
                "per_fold": folds}

    # Round 3：改排序键——用「预测超额 / 波动」提高相对胜率（低波动更容易赢相对）
    for f in preds.values():
        atr = f["atr_pct"].astype(float).clip(lower=1.0)
        f["rk_score"] = f["lgbm"]
        f["rk_sharpe"] = f["lgbm"] / atr
        f["rk_lowvol"] = -atr
        f["rk_mix"] = f["lgbm"] - 0.03 * atr
    base = lambda d: (d.lgbm > 0) & (d.idx_pct > 0.5) & (d.breadth > 0.55)
    res = []
    r0 = run(base, "baseline")
    if r0:
        res.append(r0)
    for pcol in ("p1", "p2", "p3"):
        for thr in (0.30, 0.35, 0.40, 0.45, 0.50, 0.55, 0.60):
            fn = (lambda pc, t: (lambda d: base(d) & (d[pc] > t)))(pcol, thr)
            r = run(fn, f"baseline+{pcol}>{thr}")
            if r:
                res.append(r)
    # Round 2：在 n≥80 区间做细化（只在前一轮表现最好的 p3 附近，联合 p1 双闸门）
    for scol in ("rk_score", "rk_sharpe", "rk_lowvol", "rk_mix"):
        for sidx in (0.0, 0.5):
            for bth in (0.5, 0.55, 0.6):
                fn = (lambda s, b: (lambda d: (d.lgbm > 0) & (d.idx_pct > s) & (d.breadth > b)))(sidx, bth)
                r = run(fn, f"sort={scol} idx>{sidx} b>{bth}", scol)
                if r:
                    res.append(r)

    res.sort(key=lambda x: (-x["ex_win"], -x["n"]))
    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
                               "baseline": "LGBM V5, score>0 & idx>0.5 & breadth>0.55 → 61.3% (n=80)",
                               "results": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{'config':30s}{'n':>5s}{'ex_win':>8s}{'cum':>9s}  perfold")
    for r in res[:18]:
        print(f"{r['config']:30s}{r['n']:5d}{r['ex_win']:7.1f}%{r['cum']:8.1f}%  {r['per_fold']}")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Walk-forward factor selection: choose factor/sign using prior years only.

At each year boundary, pick the factor with the highest absolute mean rank IC
on the prior label window; apply it (with the same fixed regime) to the next
year. Top1 only, hold3, costs, open limit-up filter.
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scipy.stats import spearmanr  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import FACTORS, build, is_main, num  # noqa: E402
from scripts.research_regime_variants import build_regime  # noqa: E402

OUT = ROOT / "artifacts" / "walkforward_selection_report.json"
REG = {}


def ic_abs(df, factor):
    ics = []
    for _, g in df.groupby("date"):
        if len(g) >= 10:
            rho = spearmanr(g[factor], g["label"]).correlation
            if rho == rho: ics.append(float(rho))
    return statistics.fmean(ics) if ics else 0.0


def signals(df, mkt, days, factor, sign):
    idx = {d: i for i, d in enumerate(days)}; sig = {}
    for d, g in df.groupby("date"):
        r = REG.get(d)
        if r is None or r["breadth"] < 0.5 or r["mkt5"] <= 0: continue
        g = g.copy(); g["score"] = sign * g[factor]
        gs = g.sort_values("score", ascending=False).head(1)
        i = idx.get(d)
        if i is None: continue
        for _, x in gs.iterrows():
            q = mkt[days[i+1]].get(x["code"])
            if not q or not valid_bar(q): continue
            if num(q.get("open")) >= limit_price(num(q.get("pre_close")), True) - 1e-8: continue
            sig[i] = [{"code": x["code"], "theme": x["code"], "signal_date": d, "amount_yuan": float(x["amount_yuan"])}]
    return sig


def run(df, mkt, days, factor, sign, start, end):
    sig = signals(df, mkt, days, factor, sign)
    if not sig: return {"ok": False}
    end_idx = days.index(end)+1 if end in days else len(days)
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=1,
                                                per_theme=10, capacity=.01, stop_pct=0, exit_mode="open",
                                                same_day_reentry=True), start=min(sig), end=end_idx)
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None}


def main() -> int:
    global REG
    mkt, days, df = build(); REG = build_regime(mkt, days)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "years": {}}
    specs = [("2024", "20220101", "20231231", "20240101", "20241231"),
             ("2025", "20220101", "20241231", "20250101", "20251231"),
             ("2026", "20220101", "20251231", "20260101", "20261231")]
    for year, tr_s, tr_e, va_s, va_e in specs:
        tr = df[(df["date"] >= tr_s) & (df["date"] <= tr_e)]
        va = df[(df["date"] >= va_s) & (df["date"] <= va_e)]
        scores = {f: ic_abs(tr, f) for f in FACTORS}
        best = max(scores, key=lambda f: abs(scores[f]))
        sign = 1 if scores[best] >= 0 else -1
        out["years"][year] = {"factor": best, "train_ic": round(scores[best],4), "sign": sign,
                              "runner_up": sorted(scores.items(), key=lambda kv: -abs(kv[1]))[1][0],
                              "result": run(va, mkt, days, best, sign, va_s, va_e)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

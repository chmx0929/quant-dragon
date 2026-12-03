#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fixed economic-prior composites; no per-year factor selection.

All component signs are fixed a priori: low dist60, low turnover, low vol20,
low amount_trend. Equal-weight ranks. Top1/Top3 only.
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import build, num  # noqa: E402
from scripts.research_regime_variants import build_regime  # noqa: E402

OUT = ROOT / "artifacts" / "fixed_composite_report.json"
REG = {}
COMBOS = {
    "dist60": ["dist60"],
    "dist60+turnover": ["dist60", "turnover"],
    "dist60+turnover+vol20": ["dist60", "turnover", "vol20"],
    "dist60+turnover+amount_trend": ["dist60", "turnover", "amount_trend"],
    "dist60+turnover+vol20+amount_trend": ["dist60", "turnover", "vol20", "amount_trend"],
}


def add_score(df, cols):
    g = df.copy()
    for c in cols:
        g[c + "_r"] = g.groupby("date")[c].rank(pct=True)
    g["score"] = -sum(g[c + "_r"] for c in cols) / len(cols)
    return g


def signals(df, mkt, days, n):
    idx = {d: i for i, d in enumerate(days)}; sig = {}
    for d, g in df.groupby("date"):
        r = REG.get(d)
        if r is None or r["breadth"] < 0.5 or r["mkt5"] <= 0: continue
        gs = g.sort_values("score", ascending=False).head(n)
        i = idx.get(d)
        if i is None: continue
        out = []
        for _, x in gs.iterrows():
            q = mkt[days[i+1]].get(x["code"])
            if not q or not valid_bar(q): continue
            if num(q.get("open")) >= limit_price(num(q.get("pre_close")), True) - 1e-8: continue
            out.append({"code": x["code"], "theme": x["code"], "signal_date": d, "amount_yuan": float(x["amount_yuan"])})
        if out: sig[i] = out
    return sig


def run(df, mkt, days, n):
    sig = signals(df, mkt, days, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, capacity=.01, stop_pct=0, exit_mode="open",
                                                same_day_reentry=True), start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "calmar": round((ann*100)/abs(mdd*100),2) if ann is not None and mdd else None,
            "n_trades": len(trades), "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None}


def main() -> int:
    global REG
    mkt, days, df = build(); REG = build_regime(mkt, days)
    o = df[(df["date"] >= "20240101") & (df["date"] <= "20261231")]
    h = df[df["date"] >= "20260101"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "combos": {}}
    for name, cols in COMBOS.items():
        g = add_score(df, cols)
        oo = g[(g["date"] >= "20240101") & (g["date"] <= "20261231")]
        hh = g[g["date"] >= "20260101"]
        out["combos"][name] = {"oos_top1": run(oo, mkt, days, 1), "oos_top3": run(oo, mkt, days, 3),
                               "holdout_top1": run(hh, mkt, days, 1), "holdout_top3": run(hh, mkt, days, 3),
                               "yearly": {y: run(g[(g["date"]>=y+"0101") & (g["date"]<=y+"1231")], mkt, days, 1) for y in ("2024","2025","2026")}}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in out["combos"].items():
        print(k, "oos1", v["oos_top1"].get("total_pct"), "oos3", v["oos_top3"].get("total_pct"), "h1", v["holdout_top1"].get("total_pct"), "h3", v["holdout_top3"].get("total_pct"), "year", {y:x.get("total_pct") for y,x in v["yearly"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

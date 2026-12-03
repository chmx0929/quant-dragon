#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Sensitivity/robustness for the positive regime-dist60 candidate."""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import build, is_main, num  # noqa: E402
from scripts.research_regime_overlay import regime, score_rows  # noqa: E402

OUT = ROOT / "artifacts" / "regime_sensitivity_report.json"
REG = {}


def signals(df, mkt, days, n, breadth_min, mkt5_min=0.0):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
    for d, g in df.groupby("date"):
        r = REG.get(d)
        if r is None or r["breadth"] < breadth_min or r["mkt5"] <= mkt5_min:
            continue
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


def run(df, mkt, days, n, breadth_min, stop=0.0, bps=0.0):
    sig = signals(df, mkt, days, n, breadth_min)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, stop_pct=stop, exit_mode="open",
                                                same_day_reentry=True, extra_slippage_bps=bps),
                   start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    rets = sorted((t["ret"] for t in trades), reverse=True)
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades),3) if trades else None,
            "best_trade_pct": round(100*rets[0],2) if rets else None, "worst_trade_pct": round(100*rets[-1],2) if rets else None,
            "top5_share_pct": round(100*sum(rets[:5])/sum(rets),2) if rets and sum(rets) else None}


def bench(mkt, days, start, end):
    cur = 1.0
    for i in range(1, len(days)):
        if days[i] < start or days[i] > end: continue
        prev = days[i-1]
        rs = [num(mkt[days[i]][c].get("close"))/num(mkt[prev][c].get("close"))-1 for c in mkt[days[i]]
              if c in mkt[prev] and is_main(c) and num(mkt[prev][c].get("close"))>0]
        if rs: cur *= 1 + statistics.fmean(rs)
    return (cur-1)*100


def main() -> int:
    global REG
    mkt, days, df = build(); REG = regime(mkt, days)
    g = score_rows(df, "dist60")
    o = g[g["date"] >= "20240101"]; h = g[g["date"] >= "20260101"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "benchmark_oos_pct": round(bench(mkt, days, "20240101", "20261231"),2),
           "benchmark_2026_pct": round(bench(mkt, days, "20260101", "20261231"),2),
           "thresholds": {}, "yearly": {}, "cost": {}}
    for b in (0.40, 0.45, 0.50, 0.55, 0.60):
        out["thresholds"][str(b)] = {"oos_top1": run(o, mkt, days, 1, b), "oos_top3": run(o, mkt, days, 3, b),
                                     "holdout_top1": run(h, mkt, days, 1, b), "holdout_top3": run(h, mkt, days, 3, b)}
    for y in ("2024", "2025", "2026"):
        d = g[(g["date"] >= y + "0101") & (g["date"] <= y + "1231")]
        out["yearly"][y] = {"top1": run(d, mkt, days, 1, 0.50), "top3": run(d, mkt, days, 3, 0.50)}
    for bps in (0, 10, 20):
        out["cost"][str(bps)] = {"oos_top1": run(o, mkt, days, 1, 0.50, bps=bps),
                                 "holdout_top1": run(h, mkt, days, 1, 0.50, bps=bps)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:7000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

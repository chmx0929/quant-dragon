#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regime overlay on the strongest factor from the library (dist60) + composite.

Fixed rules, no per-year tuning:
- dist60 sign -1 (below MA60 / oversold)
- regime filter: breadth >= 50% or market 5d return > 0
- stop: 0/8%
- Top1/Top3, hold3, T+1->T+4, costs, open limit-up filter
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
from scripts.research_factor_library import build, is_main, num  # noqa: E402

OUT = ROOT / "artifacts" / "regime_overlay_report.json"


def regime(mkt, days):
    out = {}
    for i, d in enumerate(days):
        if i < 21: continue
        above = 0; total = 0; rets = []
        for c, q in mkt[d].items():
            if not is_main(c): continue
            closes = [num(mkt[days[j]].get(c, {}).get("close")) for j in range(i-20, i+1)]
            if len(closes) < 21 or not all(closes): continue
            ma20 = sum(closes[-20:])/20
            total += 1
            if closes[-1] > ma20: above += 1
            if closes[-6] > 0: rets.append(closes[-1]/closes[-6]-1)
        if total:
            out[d] = {"breadth": above/total, "mkt5": statistics.fmean(rets) if rets else 0}
    return out


def score_rows(df, kind):
    cols = {
        "dist60": ["dist60"], "composite": ["dist60", "vol20", "turnover", "amount_trend", "log_amount"],
    }[kind]
    signs = {c: -1 for c in cols}
    g = df.copy()
    for c in cols:
        g[c + "_r"] = g.groupby("date")[c].rank(pct=True)
    g["score"] = sum(signs[c] * g[c + "_r"] for c in cols) / len(cols)
    return g


def signals(df, mkt, days, n, breadth=True, mkt5=True):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
    for d, g in df.groupby("date"):
        r = REG.get(d)
        if r is None: continue
        if breadth and r["breadth"] < 0.5: continue
        if mkt5 and r["mkt5"] <= 0: continue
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


def run(df, mkt, days, n, stop, breadth=True, mkt5=True):
    sig = signals(df, mkt, days, n, breadth, mkt5)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, stop_pct=stop, exit_mode="open",
                                                same_day_reentry=True), start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades),3) if trades else None}


def main() -> int:
    global REG
    mkt, days, df = build()
    REG = regime(mkt, days)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "scenarios": {}}
    for kind in ("dist60", "composite"):
        g = score_rows(df, kind)
        for st in (0, 8):
            for b, m5, tag in ((True, True, "breadth+mkt5"), (False, False, "no_filter")):
                o = g[g["date"] >= "20240101"]
                h = g[g["date"] >= "20260101"]
                out["scenarios"][kind + "_" + tag + "_stop" + str(st)] = {
                    "oos_top1": run(o, mkt, days, 1, st, b, m5),
                    "oos_top3": run(o, mkt, days, 3, st, b, m5),
                    "holdout_top1": run(h, mkt, days, 1, st, b, m5),
                    "holdout_top3": run(h, mkt, days, 3, st, b, m5),
                }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in out["scenarios"].items():
        print(k, "oos1", v["oos_top1"].get("total_pct"), "mdd", v["oos_top1"].get("mdd_pct"), "h1", v["holdout_top1"].get("total_pct"), "h3", v["holdout_top3"].get("total_pct"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

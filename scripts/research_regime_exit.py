#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regime-close forced exit test for the positive candidate."""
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
from scripts.research_regime_overlay import score_rows  # noqa: E402
from scripts.research_regime_variants import build_regime  # noqa: E402

OUT = ROOT / "artifacts" / "regime_exit_report.json"
REG = {}


def signals(df, mkt, days, n=1):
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


def exit_dates_for(days):
    out = []
    for i in range(1, len(days)):
        r = REG.get(days[i-1])
        if r is None or r["breadth"] < 0.5 or r["mkt5"] <= 0:
            out.append(days[i])
    return tuple(sorted(set(out)))


def run(df, mkt, days, n=1, forced=()):
    sig = signals(df, mkt, days, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, capacity=0.01, stop_pct=0, exit_mode="open",
                                                same_day_reentry=True, forced_exit_dates=forced),
                   start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "calmar": round((ann*100)/abs(mdd*100),2) if ann is not None and mdd else None,
            "n_trades": len(trades), "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades),3) if trades else None}


def main() -> int:
    global REG
    mkt, days, df = build(); REG = build_regime(mkt, days)
    g = score_rows(df, "dist60")
    o = g[(g["date"] >= "20240101") & (g["date"] <= "20261231")]
    h = g[g["date"] >= "20260101"]
    forced = exit_dates_for(days)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "forced_days": len(forced), "variants": {}}
    for label, fd in (("no_exit", ()), ("regime_exit", forced)):
        out["variants"][label] = {
            "oos_top1": run(o, mkt, days, 1, fd), "oos_top3": run(o, mkt, days, 3, fd),
            "holdout_top1": run(h, mkt, days, 1, fd), "holdout_top3": run(h, mkt, days, 3, fd),
            "yearly": {y: run(g[(g["date"]>=y+"0101") & (g["date"]<=y+"1231")], mkt, days, 1, fd) for y in ("2024","2025","2026")},
            "cap10m": run(o, mkt, days, 1, fd) if False else None,
        }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

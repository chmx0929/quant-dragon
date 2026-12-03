#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small pre-specified filter grid on the regime-dist60 candidate.

No Top5. All filters are known at T close. Report OOS/yearly/holdout Top1/Top3.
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
from scripts.research_regime_overlay import regime, score_rows  # noqa: E402

OUT = ROOT / "artifacts" / "regime_filter_report.json"
REG = {}


def apply_filter(g, name):
    g = g.copy()
    if name == "none": return g
    if name == "dist5_pos": return g[g["dist5"] > 0]
    if name == "pct_pos": return g[g["pct"] > 0]
    if name == "dist20_gt_-10": return g[g["dist20"] > -0.10]
    if name == "amount_trend_gt1": return g[g["amount_trend"] > 1]
    if name == "limit0": return g[g["limit_count20"] == 0]
    if name == "vol_below_med":
        med = g["vol20"].median()
        return g[g["vol20"] <= med]
    if name == "combo":
        med = g["vol20"].median()
        return g[(g["dist5"] > 0) & (g["pct"] > 0) & (g["vol20"] <= med)]
    return g


def signals(df, mkt, days, n):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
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
                                                per_theme=10, stop_pct=0, exit_mode="open",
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
    mkt, days, df = build(); REG = regime(mkt, days)
    g = score_rows(df, "dist60")
    o = g[g["date"] >= "20240101"]; h = g[g["date"] >= "20260101"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "filters": {}}
    for name in ["none", "dist5_pos", "pct_pos", "dist20_gt_-10", "amount_trend_gt1", "limit0", "vol_below_med", "combo"]:
        of = apply_filter(o, name); hf = apply_filter(h, name)
        out["filters"][name] = {"filtered_rows": len(of), "oos_top1": run(of, mkt, days, 1), "oos_top3": run(of, mkt, days, 3),
                                 "holdout_top1": run(hf, mkt, days, 1), "holdout_top3": run(hf, mkt, days, 3),
                                 "yearly": {y: run(apply_filter(g[(g["date"]>=y+"0101") & (g["date"]<=y+"1231")], name), mkt, days, 1) for y in ("2024","2025","2026")}}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in out["filters"].items():
        print(k, "rows", v["filtered_rows"], "oos1", v["oos_top1"].get("total_pct"), "oos3", v["oos_top3"].get("total_pct"), "h1", v["holdout_top1"].get("total_pct"), "h3", v["holdout_top3"].get("total_pct"), "year", {y:x.get("total_pct") for y,x in v["yearly"].items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

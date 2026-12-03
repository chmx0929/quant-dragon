#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Attribution/capacity/rolling audit for the positive regime-dist60 candidate."""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_factor_library import build, is_main, num  # noqa: E402
from scripts.research_regime_overlay import score_rows  # noqa: E402
from scripts.research_regime_variants import build_regime  # noqa: E402

OUT = ROOT / "artifacts" / "candidate_attribution_report.json"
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


def run(df, mkt, days, capital=1_000_000, cap=0.01, bps=0.0, n=1):
    sig = signals(df, mkt, days, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=capital, max_positions=n,
                                                per_theme=10, capacity=cap, extra_slippage_bps=bps,
                                                stop_pct=0, exit_mode="open", same_day_reentry=True),
                   start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades),3) if trades else None,
            "trades": trades, "curve": curve, "start": days[min(sig)]}


def period(df, mkt, days, start, end, n=1):
    sub = df[(df["date"] >= start) & (df["date"] <= end)]
    sig = signals(sub, mkt, days, n)
    if not sig: return {"ok": False}
    end_idx = days.index(end) + 1 if end in days else len(days)
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, capacity=0.01, stop_pct=0, exit_mode="open",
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
    g = score_rows(df, "dist60")
    o = g[(g["date"] >= "20240101") & (g["date"] <= "20261231")]
    h = g[g["date"] >= "20260101"]
    base = run(o, mkt, days)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "base": {k:v for k,v in base.items() if k not in ("trades","curve","start")}}
    # half-year blocks
    periods = [("2024H1","20240101","20240630"),("2024H2","20240701","20241231"),
               ("2025H1","20250101","20250630"),("2025H2","20250701","20251231"),
               ("2026YTD","20260101","20261231")]
    out["periods"] = {name: period(o, mkt, days, s, e) for name, s, e in periods}
    # capacity / cost
    out["capacity"] = {str(c): {k:v for k,v in run(o, mkt, days, capital=c).items() if k not in ("trades","curve","start")} for c in (1_000_000, 10_000_000, 100_000_000)}
    out["slippage"] = {str(b): {k:v for k,v in run(o, mkt, days, bps=b).items() if k not in ("trades","curve","start")} for b in (0,10,20,50)}
    # trade attribution
    tr = base["trades"]
    rets = sorted((t["ret"] for t in tr), reverse=True)
    out["trade_stats"] = {"n": len(rets), "best_pct": round(100*rets[0],2) if rets else None,
                          "worst_pct": round(100*rets[-1],2) if rets else None,
                          "top5_share_pct": round(100*sum(rets[:5])/sum(rets),2) if rets and sum(rets) else None,
                          "positive": sum(1 for x in rets if x>0), "negative": sum(1 for x in rets if x<=0)}
    # bootstrap trade returns (confidence interval of compounded result)
    rng = np.random.default_rng(42); n = len(rets); boots = []
    for _ in range(2000):
        sample = rng.choice(rets, size=n, replace=True)
        boots.append(float(np.prod(1+sample)-1))
    boots.sort()
    out["bootstrap_total_pct"] = {"p05": round(100*boots[50],2), "p50": round(100*boots[1000],2), "p95": round(100*boots[1950],2)}
    # monthly equity from base
    curve = base["curve"]; start_i = days.index(base["start"])
    monthly = {}
    for j, v in enumerate(curve):
        d = days[start_i+j]
        monthly.setdefault(d[:6], []).append(v)
    out["monthly"] = {m: round(100*(vs[-1]/vs[0]-1),2) for m, vs in monthly.items()}
    out["holdout"] = {k:v for k,v in run(h, mkt, days).items() if k not in ("trades","curve","start")}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k:v for k,v in out.items() if k not in ("monthly",)}, ensure_ascii=False, indent=1)[:7000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

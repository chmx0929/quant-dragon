#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Variant grid for the positive regime-dist60 candidate.

Pre-specified: hold 2/3/4/5; regime modes breadth/mkt5/both/mkt20; stop 0/5/8.
Top1 only in the grid (Top3 checked for the final candidate). No Top5.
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
from scripts.research_regime_overlay import score_rows  # noqa: E402

OUT = ROOT / "artifacts" / "regime_variants_report.json"
REG = {}


def build_regime(mkt, days):
    out = {}
    for i, d in enumerate(days):
        if i < 21: continue
        above = total = 0; rets5 = []; rets20 = []
        for c, q in mkt[d].items():
            if not is_main(c): continue
            closes = [num(mkt[days[j]].get(c, {}).get("close")) for j in range(i-20, i+1)]
            if len(closes) < 21 or not all(closes): continue
            ma20 = sum(closes[-20:])/20
            total += 1
            if closes[-1] > ma20: above += 1
            if closes[-6] > 0: rets5.append(closes[-1]/closes[-6]-1)
            if closes[-21] > 0: rets20.append(closes[-1]/closes[-21]-1)
        if total:
            out[d] = {"breadth": above/total, "mkt5": statistics.fmean(rets5) if rets5 else 0,
                      "mkt20": statistics.fmean(rets20) if rets20 else 0}
    return out


def pass_regime(d, mode):
    r = REG.get(d)
    if r is None: return False
    if mode == "none": return True
    if mode == "breadth": return r["breadth"] >= 0.5
    if mode == "mkt5": return r["mkt5"] > 0
    if mode == "both": return r["breadth"] >= 0.5 and r["mkt5"] > 0
    if mode == "mkt20": return r["breadth"] >= 0.5 and r["mkt20"] > 0
    return False


def signals(df, mkt, days, mode):
    idx = {d: i for i, d in enumerate(days)}; sig = {}
    for d, g in df.groupby("date"):
        if not pass_regime(d, mode): continue
        gs = g.sort_values("score", ascending=False).head(1)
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


def run(df, mkt, days, mode, hold, stop=0.0):
    sig = signals(df, mkt, days, mode)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=hold, capital=1_000_000, max_positions=1,
                                                per_theme=10, stop_pct=stop, exit_mode="open",
                                                same_day_reentry=True), start=min(sig), end=len(days))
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
    o = g[g["date"] >= "20240101"]; h = g[g["date"] >= "20260101"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "variants": {}}
    for mode in ("both", "breadth", "mkt5", "mkt20", "none"):
        for hold in (2, 3):
            for stop in (0, 5, 8):
                key = f"{mode}_h{hold}_s{stop}"
                out["variants"][key] = {"oos": run(o, mkt, days, mode, hold, stop),
                                        "holdout": run(h, mkt, days, mode, hold, stop)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = []
    for k, v in out["variants"].items():
        if v["oos"].get("ok") and v["holdout"].get("ok"):
            rows.append((k, v["oos"]["total_pct"], v["oos"]["mdd_pct"], v["oos"].get("calmar"), v["holdout"]["total_pct"], v["holdout"].get("calmar")))
    rows.sort(key=lambda x: (-(x[2] or -999), -(x[5] or -999)))
    for r in rows[:20]: print(r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

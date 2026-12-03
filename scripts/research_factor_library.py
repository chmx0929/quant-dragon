#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cross-sectional factor library: fixed signs from 2022-2023, OOS 2024-2026.

Top1/Top3 only. Hold3: T+1 open entry -> T+4 open exit (matches hold_days=3).
A-share T+1, costs, actual open limit-up filter, same-day reentry.
"""
from __future__ import annotations

import json
import math
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import spearmanr  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "factor_library_report.json"
START = "20220104"
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
FACTORS = ["ret1", "ret3", "ret5", "ret20", "ret60", "vol20", "turnover", "log_amount",
           "log_circ", "vr", "dist20", "dist60", "range_pos", "breakout20", "limit_count20",
           "illiq", "max_ret5", "min_ret5", "up_days5", "down_days5", "amount_trend"]


def num(v, d=0.0):
    try: return float(v)
    except (TypeError, ValueError): return d


def is_main(c): return c.split(".")[0].startswith(MAIN)
def is_st(n): return "ST" in (n or "").upper()


def hist(mkt, days, code, i):
    closes, highs, lows, amts = [], [], [], []
    for d in days[max(0, i-60):i+1]:
        q = mkt[d].get(code)
        if q is None: continue
        closes.append(num(q.get("close"))); highs.append(num(q.get("high")))
        lows.append(num(q.get("low"))); amts.append(num(q.get("amount")))
    return closes, highs, lows, amts


def build():
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(d for d in mkt if d >= START)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    rows = []
    for i, day in enumerate(days):
        if i < 61 or i + 4 >= len(days): continue
        day_rows = []
        for code, q in mkt[day].items():
            if not is_main(code) or is_st(str((meta.get(code) or {}).get("name") or "")): continue
            pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
            turnover = num(q.get("turnover_rate")); circ = num(q.get("circ_mv")) / 1e4
            if pct >= 9.8 or amount < 2 or not (1 <= turnover <= 25) or circ < 30: continue
            closes, highs, lows, amts = hist(mkt, days, code, i)
            if len(closes) < 61 or len(amts) < 21: continue
            o1 = num(mkt[days[i+1]].get(code, {}).get("open"))
            o4 = num(mkt[days[i+4]].get(code, {}).get("open"))
            if o1 <= 0 or o4 <= 0: continue
            rets = [closes[j] / closes[j-1] - 1 for j in range(len(closes)-20, len(closes)) if closes[j-1]]
            hi20 = max(highs[-20:]); lo20 = min(lows[-20:])
            day_rows.append({
                "date": day, "code": code, "amount_yuan": num(q.get("amount")) * 1000,
                "fwd": o4 / o1 - 1,
                "pct": pct, "ret1": pct / 100, "ret3": closes[-1]/closes[-4]-1,
                "ret5": closes[-1]/closes[-6]-1, "ret20": closes[-1]/closes[-21]-1,
                "ret60": closes[-1]/closes[-61]-1,
                "vol20": statistics.stdev(rets) * 100 if len(rets) > 1 else 0,
                "turnover": turnover, "log_amount": math.log1p(amount), "log_circ": math.log1p(circ),
                "vr": amts[-1] / (sum(amts[-6:-1])/5) if sum(amts[-6:-1]) > 0 else 0,
                "dist5": closes[-1]/(sum(closes[-5:])/5)-1,
                "dist20": closes[-1]/(sum(closes[-20:])/20)-1,
                "dist60": closes[-1]/(sum(closes[-60:])/60)-1,
                "range_pos": (closes[-1]-lo20)/(hi20-lo20) if hi20>lo20 else 0.5,
                "breakout20": closes[-1]/hi20-1 if hi20 else 0,
                "limit_count20": sum(1 for k in range(len(closes)-20, len(closes)) if closes[k]/closes[k-1]-1 >= 0.098),
                "illiq": statistics.fmean(abs(rets[j]) / max(amts[-20+j]/1e5, 0.1) for j in range(20)) if rets else 0,
                "max_ret5": max(rets[-5:]) if len(rets)>=5 else 0, "min_ret5": min(rets[-5:]) if len(rets)>=5 else 0,
                "up_days5": sum(1 for k in range(len(closes)-5, len(closes)) if closes[k] > closes[k-1]),
                "down_days5": sum(1 for k in range(len(closes)-5, len(closes)) if closes[k] < closes[k-1]),
                "amount_trend": (sum(amts[-5:])/5) / (sum(amts[-20:])/20) if sum(amts[-20:]) > 0 else 0,
            })
        if not day_rows: continue
        mf = statistics.fmean(r["fwd"] for r in day_rows)
        for r in day_rows:
            r["label"] = r["fwd"] - mf
            rows.append(r)
    return mkt, days, pd.DataFrame(rows).replace([np.inf, -np.inf], np.nan).fillna(0.0)


def signals(df, factor, sign, mkt, days, n):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
    for d, g in df.groupby("date"):
        g = g.copy(); g["score"] = sign * g[factor]
        gs = g.sort_values("score", ascending=False).head(n)
        i = idx.get(d)
        if i is None: continue
        out = []
        for _, r in gs.iterrows():
            q = mkt[days[i+1]].get(r["code"])
            if not q or not valid_bar(q): continue
            if num(q.get("open")) >= limit_price(num(q.get("pre_close")), True) - 1e-8: continue
            out.append({"code": r["code"], "theme": r["code"], "signal_date": d,
                        "amount_yuan": float(r["amount_yuan"])})
        if out: sig[i] = out
    return sig


def run(df, factor, sign, mkt, days, n):
    sig = signals(df, factor, sign, mkt, days, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, stop_pct=EXEC_STOP_PCT,
                                                exit_mode=EXEC_EXIT_MODE, same_day_reentry=True),
                   start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1]/curve[0]-1 if curve else 0
    m = len(curve); ann = (1+total)**(252/m)-1 if m and total>-1 else None
    mdd = min([v/max(curve[:i+1])-1 for i,v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100,2), "ann_pct": round(ann*100,2) if ann is not None else None,
            "mdd_pct": round(mdd*100,2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades),2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades),3) if trades else None}


def ic_of(df, factor, sign):
    ics = []
    for _, g in df.groupby("date"):
        if len(g) >= 10:
            rho = spearmanr(sign*g[factor], g["label"]).correlation
            if rho == rho: ics.append(float(rho))
    return round(statistics.fmean(ics),4) if ics else None


def main() -> int:
    mkt, days, df = build()
    print("rows", len(df), "dates", df["date"].nunique())
    train = df[df["date"] <= "20231231"]
    oos = df[df["date"] >= "20240101"]
    hold = df[df["date"] >= "20260101"]
    results = []
    for f in FACTORS:
        tr_ic = ic_of(train, f, 1)
        if tr_ic is None: continue
        sign = 1 if tr_ic >= 0 else -1
        base = {"factor": f, "train_ic": tr_ic, "sign": sign, "oos_ic": ic_of(oos, f, sign)}
        base["top1"] = run(oos, f, sign, mkt, days, 1)
        base["top3"] = run(oos, f, sign, mkt, days, 3)
        base["holdout_top1"] = run(hold, f, sign, mkt, days, 1)
        base["holdout_top3"] = run(hold, f, sign, mkt, days, 3)
        results.append(base)
    results.sort(key=lambda x: -(x["top1"].get("total_pct", -999)))
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "protocol": "factor sign fixed by 2022-2023 IC; OOS 2024-2026; Top1/Top3; hold3 T+1->T+4; costs; open limit-up filter",
           "rows": len(df), "factors": results}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in results[:12]:
        print(r["factor"], "sign", r["sign"], "oosIC", r["oos_ic"], "top1", r["top1"].get("total_pct"), "top3", r["top3"].get("total_pct"), "hold1", r["holdout_top1"].get("total_pct"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

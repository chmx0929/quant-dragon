#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Execution-aware ranking: fill probability * net executable return.

At T close we predict:
  1) P(T+1 open is fillable, i.e. not limit-up)
  2) net 1-day return T+1 open -> T+2 open, trained only on fillable rows
Score = P(fill) * E[net].
Execution then applies actual T+1 open filters (limit-up / optional gap cap).
Only Top1/Top3; no Top5.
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
from lightgbm import LGBMClassifier, LGBMRegressor  # noqa: E402
from scipy.stats import spearmanr  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, limit_price, simulate, valid_bar  # noqa: E402
from scripts.research_walkforward_v2 import BLOCKS  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "fillable_rank_report.json"
START = "20220104"
FEATURES = ["pct", "log_amount", "turnover", "log_circ", "dist5", "dist10", "dist20", "dist60",
            "mom5", "mom20", "mom60", "vol20", "vr", "range_pos", "breakout20", "rel5"]
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
COST = 0.003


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
        if i < 61 or i + 2 >= len(days): continue
        day_rows = []
        for code, q in mkt[day].items():
            if not is_main(code) or is_st(str((meta.get(code) or {}).get("name") or "")): continue
            pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
            turnover = num(q.get("turnover_rate")); circ = num(q.get("circ_mv")) / 1e4
            if pct >= 9.8 or amount < 2 or not (1 <= turnover <= 25) or circ < 30: continue
            closes, highs, lows, amts = hist(mkt, days, code, i)
            if len(closes) < 61 or len(amts) < 6: continue
            q1 = mkt[days[i+1]].get(code); q2 = mkt[days[i+2]].get(code)
            if not q1 or not q2 or not valid_bar(q1): continue
            o1 = num(q1.get("open")); o2 = num(q2.get("open"))
            if o1 <= 0 or o2 <= 0: continue
            up = limit_price(num(q1.get("pre_close")), True)
            fillable = 1 if o1 < up - 1e-8 else 0
            gross = o2 / o1 - 1
            net = gross - COST
            close = closes[-1]
            ma5 = sum(closes[-5:]) / 5; ma10 = sum(closes[-10:]) / 10
            ma20 = sum(closes[-20:]) / 20; ma60 = sum(closes[-60:]) / 60
            hi20 = max(highs[-20:]); lo20 = min(lows[-20:])
            rets = [closes[j] / closes[j-1] - 1 for j in range(len(closes)-20, len(closes)) if closes[j-1]]
            prev5 = sum(amts[-6:-1]) / 5
            day_rows.append({"date": day, "code": code, "amount_yuan": num(q.get("amount")) * 1000,
                             "fillable": fillable, "net": net, "gross": gross, "o1": o1, "gap": o1/close - 1,
                             "pct": pct, "log_amount": math.log1p(amount), "turnover": turnover,
                             "log_circ": math.log1p(circ), "dist5": close/ma5-1, "dist10": close/ma10-1,
                             "dist20": close/ma20-1, "dist60": close/ma60-1, "mom5": close/closes[-6]-1,
                             "mom20": close/closes[-21]-1, "mom60": close/closes[-61]-1,
                             "vol20": statistics.stdev(rets)*100 if len(rets)>1 else 0,
                             "vr": amts[-1]/prev5 if prev5>0 else 0,
                             "range_pos": (close-lo20)/(hi20-lo20) if hi20>lo20 else .5,
                             "breakout20": close/hi20-1 if hi20 else 0})
        if not day_rows: continue
        m5 = statistics.fmean(r["mom5"] for r in day_rows)
        for r in day_rows:
            r["rel5"] = (r["mom5"] - m5) * 100
            r["label"] = r["net"] if r["fillable"] else -0.02
            rows.append(r)
    return mkt, days, pd.DataFrame(rows).fillna(0.0)


def topn(df, mkt, days, n, gap_cap):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
    for d, g in df.groupby("date"):
        gs = g.sort_values("score", ascending=False).head(n)
        i = idx.get(d)
        if i is None: continue
        signal = []
        for _, r in gs.iterrows():
            if _fill_ok(mkt[days[i+1]].get(r["code"]), r["code"], mkt[d], gap_cap):
                signal.append({"code": r["code"], "theme": r["code"], "signal_date": d,
                               "amount_yuan": float(r["amount_yuan"])})
        if signal: sig[i] = signal
    return sig


def _fill_ok(q, code, prev_q, gap_cap):
    if not q or not valid_bar(q): return False
    o = num(q.get("open")); up = limit_price(num(q.get("pre_close")), True)
    if o >= up - 1e-8: return False
    if gap_cap is not None:
        close = num(prev_q.get(code, {}).get("close"))
        if close > 0 and o / close - 1 > gap_cap: return False
    return True


def portfolio(df, mkt, days, n, gap_cap=None):
    sig = topn(df, mkt, days, n, gap_cap)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=n,
                                                per_theme=10, stop_pct=EXEC_STOP_PCT,
                                                exit_mode=EXEC_EXIT_MODE, same_day_reentry=True),
                   start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1] / curve[0] - 1 if curve else 0
    m = len(curve)
    ann = (1 + total) ** (252 / m) - 1 if m and total > -1 else None
    mdd = min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total*100, 2), "ann_pct": round(ann*100, 2) if ann is not None else None,
            "mdd_pct": round(mdd*100, 2), "n_trades": len(trades),
            "win_pct": round(100*sum(1 for t in trades if t["ret"]>0)/len(trades), 2) if trades else None,
            "mean_trade_pct": round(100*statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "equity": curve, "start": days[min(sig)]}


def eval(df, mkt, days, tag, gap_cap=None):
    ics, r1, r2, r3 = [], [], [], []
    for d, g in df.groupby("date"):
        gs = g.sort_values("score", ascending=False)
        if len(gs) >= 10:
            rho = spearmanr(gs["score"], gs["label"]).correlation
            if rho == rho: ics.append(float(rho))
        if len(gs) >= 3:
            r1.append(float(gs.iloc[0]["label"])); r2.append(float(gs.iloc[1]["label"])); r3.append(float(gs.iloc[2]["label"]))
    p1 = portfolio(df, mkt, days, 1, gap_cap); p3 = portfolio(df, mkt, days, 3, gap_cap)
    start = days.index(p1["start"]); bench = 1.0
    for i in range(start+1, len(days)):
        prev, d = days[i-1], days[i]
        rs = [num(mkt[d][c].get("close"))/num(mkt[prev][c].get("close"))-1 for c in mkt[d] if c in mkt[prev] and is_main(c) and num(mkt[prev][c].get("close"))>0]
        if rs: bench *= 1 + statistics.fmean(rs)
    b = (bench-1)*100
    return {"tag": tag, "ic": round(statistics.fmean(ics),4) if ics else None,
            "rank1": round(100*statistics.fmean(r1),3) if r1 else None,
            "rank2": round(100*statistics.fmean(r2),3) if r2 else None,
            "rank3": round(100*statistics.fmean(r3),3) if r3 else None,
            "top1": {k:v for k,v in p1.items() if k not in ("equity","start")},
            "top3": {k:v for k,v in p3.items() if k not in ("equity","start")},
            "benchmark_pct": round(b,2), "top1_minus_bench": round(p1["total_pct"]-b,2),
            "top3_minus_bench": round(p3["total_pct"]-b,2),
            "rank_monotonic": bool(r1 and r2 and r3 and statistics.fmean(r1)>statistics.fmean(r2)>statistics.fmean(r3)),
            "top1_better_than_top3": bool(p1["ok"] and p3["ok"] and p1["total_pct"]>p3["total_pct"])}


def main() -> int:
    mkt, days, df = build()
    print("rows", len(df), "fill_rate", round(100*df["fillable"].mean(),2), "dates", df["date"].nunique())
    pred = []
    for bi, bstart in enumerate(BLOCKS):
        bend = BLOCKS[bi+1] if bi+1 < len(BLOCKS) else "99999999"
        train = df[df["date"] < bstart]; val = df[(df["date"]>=bstart)&(df["date"]<bend)].copy()
        if len(train)<20000 or val.empty: continue
        fillm = LGBMClassifier(n_estimators=300, learning_rate=.03, num_leaves=31, min_child_samples=100,
                               subsample=.8, colsample_bytree=.8, class_weight="balanced", random_state=42, n_jobs=4, verbosity=-1)
        fillm.fit(train[FEATURES], train["fillable"])
        retm = LGBMRegressor(n_estimators=300, learning_rate=.03, num_leaves=31, min_child_samples=100,
                             subsample=.8, colsample_bytree=.8, random_state=42, n_jobs=4, verbosity=-1)
        tr = train[train["fillable"] == 1]
        retm.fit(tr[FEATURES], tr["net"])
        val["p_fill"] = fillm.predict_proba(val[FEATURES])[:,1]
        val["pred_net"] = retm.predict(val[FEATURES])
        val["score"] = val["p_fill"] * val["pred_net"]
        pred.append(val)
    oos = pd.concat(pred, ignore_index=True)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "protocol": "P(fill)*E(net) at T close; entry T+1 open, exit T+2 open; hold1; Top1/Top3 only; costs; actual open limit/gap filter",
           "rows": len(df), "fill_rate_pct": round(100*df["fillable"].mean(),2), "oos": {}, "holdout_2026": {}}
    out["oos"]["base"] = eval(oos, mkt, days, "base")
    out["oos"]["gap_cap_5pct"] = eval(oos, mkt, days, "gap_cap_5pct", 0.05)
    out["oos"]["gap_cap_3pct"] = eval(oos, mkt, days, "gap_cap_3pct", 0.03)
    # 2026 holdout
    tr = df[df["date"] < "20260101"]; ho = df[df["date"] >= "20260101"].copy()
    fillm = LGBMClassifier(n_estimators=300, learning_rate=.03, num_leaves=31, min_child_samples=100,
                           subsample=.8, colsample_bytree=.8, class_weight="balanced", random_state=42, n_jobs=4, verbosity=-1)
    fillm.fit(tr[FEATURES], tr["fillable"])
    retm = LGBMRegressor(n_estimators=300, learning_rate=.03, num_leaves=31, min_child_samples=100,
                         subsample=.8, colsample_bytree=.8, random_state=42, n_jobs=4, verbosity=-1)
    trf = tr[tr["fillable"] == 1]; retm.fit(trf[FEATURES], trf["net"])
    ho["p_fill"] = fillm.predict_proba(ho[FEATURES])[:,1]; ho["pred_net"] = retm.predict(ho[FEATURES]); ho["score"] = ho["p_fill"]*ho["pred_net"]
    out["holdout_2026"] = eval(ho, mkt, days, "holdout_2026")
    pos = bool(out["oos"]["base"]["top1_minus_bench"] > 0 and out["oos"]["base"]["rank_monotonic"]
               and out["oos"]["base"]["top1_better_than_top3"] and out["holdout_2026"]["top1"]["total_pct"] > 0
               and out["holdout_2026"]["rank_monotonic"])
    out["verdict"] = "positive" if pos else "negative"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k:v for k,v in out.items() if k not in ("oos",)}, ensure_ascii=False, indent=1)[:5000])
    print("oos base", out["oos"]["base"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

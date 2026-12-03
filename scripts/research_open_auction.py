#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Next hypothesis: T+1 open auction/承接, 1-day hold (T+1 open -> T+2 open).

A-share T+1 means we cannot buy T+1 open and sell T+1 close. So:
  - decision at T close features + T+1 open gap (known at auction)
  - entry T+1 open, exit T+2 open (hold_days=1)
  - label = open[T+2]/open[T+1]-1 - cross-sectional mean
No Top5; only Top1/Top3; rank1/2/3 monotonicity is the test.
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
from lightgbm import LGBMRanker, LGBMRegressor  # noqa: E402
from scipy.stats import spearmanr  # noqa: E402
from sklearn.linear_model import Ridge  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402
from scripts.research_walkforward_v2 import BLOCKS  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "open_auction_report.json"
START = "20220104"
CLOSE_FEATURES = ["pct", "log_amount", "turnover", "log_circ", "dist5", "dist20", "dist60",
                  "mom5", "mom20", "mom60", "vol20", "vr", "range_pos", "breakout20", "rel5"]
GAP_FEATURES = ["gap", "open_vs_ma5", "open_vs_hi20"]
FEATURES = CLOSE_FEATURES + GAP_FEATURES
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def is_main(code): return code.split(".")[0].startswith(MAIN)
def is_st(name): return "ST" in (name or "").upper()


def arrays(mkt, days, code, i):
    closes, highs, lows, amts = [], [], [], []
    for d in days[max(0, i - 60):i + 1]:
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
        if i < 61 or i + 2 >= len(days):
            continue
        day_rows = []
        for code, q in mkt[day].items():
            if not is_main(code) or is_st(str((meta.get(code) or {}).get("name") or "")):
                continue
            pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
            turnover = num(q.get("turnover_rate")); circ = num(q.get("circ_mv")) / 1e4
            if pct >= 9.8 or amount < 2 or not (1 <= turnover <= 25) or circ < 30:
                continue
            closes, highs, lows, amts = arrays(mkt, days, code, i)
            if len(closes) < 61 or len(amts) < 6:
                continue
            close = closes[-1]
            ma5 = sum(closes[-5:]) / 5; ma20 = sum(closes[-20:]) / 20; ma60 = sum(closes[-60:]) / 60
            hi20 = max(highs[-20:]); lo20 = min(lows[-20:])
            rets = [closes[j] / closes[j-1] - 1 for j in range(len(closes)-20, len(closes)) if closes[j-1]]
            prev5 = sum(amts[-6:-1]) / 5
            o1 = num(mkt[days[i+1]].get(code, {}).get("open")); o2 = num(mkt[days[i+2]].get(code, {}).get("open"))
            if o1 <= 0 or o2 <= 0 or close <= 0:
                continue
            gap = o1 / close - 1
            day_rows.append({
                "date": day, "code": code, "o1": o1, "o2": o2,
                "fwd": o2 / o1 - 1,
                "pct": pct, "log_amount": math.log1p(amount), "turnover": turnover,
                "log_circ": math.log1p(circ), "dist5": close/ma5 - 1, "dist20": close/ma20 - 1,
                "dist60": close/ma60 - 1, "mom5": close/closes[-6] - 1,
                "mom20": close/closes[-21] - 1, "mom60": close/closes[-61] - 1,
                "vol20": statistics.stdev(rets) * 100 if len(rets) > 1 else 0,
                "vr": amts[-1] / prev5 if prev5 > 0 else 0,
                "range_pos": (close - lo20) / (hi20 - lo20) if hi20 > lo20 else 0.5,
                "breakout20": close / hi20 - 1 if hi20 else 0,
                "gap": gap, "open_vs_ma5": o1 / ma5 - 1, "open_vs_hi20": o1 / hi20 - 1,
            })
        if not day_rows: continue
        m5 = statistics.fmean(r["mom5"] for r in day_rows)
        mf = statistics.fmean(r["fwd"] for r in day_rows)
        for r in day_rows:
            r["rel5"] = (r["mom5"] - m5) * 100
            r["label"] = r["fwd"] - mf
            r["label_end"] = days[i+2]
            rows.append(r)
    df = pd.DataFrame(rows)
    for f in FEATURES:
        df[f] = df.groupby("date")[f].rank(pct=True) * 2 - 1
    return mkt, days, df.fillna(0.0)


def signals_topn(df, mkt, days, n):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
    for d, g in df.groupby("date"):
        gs = g.sort_values("pred", ascending=False).head(n)
        i = idx.get(d)
        if i is None: continue
        sig[i] = [{"code": r["code"], "theme": r["code"], "signal_date": d,
                   "amount_yuan": num(mkt[d].get(r["code"], {}).get("amount")) * 1000}
                  for _, r in gs.iterrows()]
    return sig


def portfolio(df, mkt, days, n):
    sig = signals_topn(df, mkt, days, n)
    if not sig: return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=n,
                                                per_theme=10, stop_pct=EXEC_STOP_PCT,
                                                exit_mode=EXEC_EXIT_MODE, same_day_reentry=True), start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1] / curve[0] - 1 if curve else 0
    n_days = len(curve)
    ann = (1 + total) ** (252 / n_days) - 1 if n_days and total > -1 else None
    mdd = min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0])
    return {"ok": True, "total_pct": round(total * 100, 2),
            "ann_pct": round(ann * 100, 2) if ann is not None else None,
            "mdd_pct": round(mdd * 100, 2), "n_trades": len(trades),
            "win_pct": round(100 * sum(1 for t in trades if t["ret"] > 0) / len(trades), 2) if trades else None,
            "mean_trade_pct": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "equity": curve, "start": days[min(sig)]}


def evaluator(df, mkt, days, tag):
    ics, r1, r2, r3 = [], [], [], []
    for d, g in df.groupby("date"):
        gs = g.sort_values("pred", ascending=False)
        if len(gs) >= 10:
            rho = spearmanr(gs["pred"], gs["label"]).correlation
            if rho == rho: ics.append(float(rho))
        if len(gs) >= 3:
            r1.append(float(gs.iloc[0]["label"])); r2.append(float(gs.iloc[1]["label"])); r3.append(float(gs.iloc[2]["label"]))
    p1 = portfolio(df, mkt, days, 1); p3 = portfolio(df, mkt, days, 3)
    # benchmark equal-weight over same window
    start = days.index(p1["start"]); bench = 1.0
    for i in range(start+1, len(days)):
        prev = days[i-1]; d = days[i]
        rs = [num(mkt[d][c].get("close")) / num(mkt[prev][c].get("close")) - 1
              for c in mkt[d] if c in mkt[prev] and is_main(c) and num(mkt[prev][c].get("close")) > 0]
        if rs: bench *= 1 + statistics.fmean(rs)
    bench_pct = (bench - 1) * 100
    # beta
    port = [p1["equity"][i] / p1["equity"][i-1] - 1 for i in range(1, len(p1["equity"])) if p1["equity"][i-1] > 0]
    br = []
    for i in range(start+1, len(days)):
        prev = days[i-1]; d = days[i]
        rs = [num(mkt[d][c].get("close")) / num(mkt[prev][c].get("close")) - 1
              for c in mkt[d] if c in mkt[prev] and is_main(c) and num(mkt[prev][c].get("close")) > 0]
        br.append(statistics.fmean(rs) if rs else 0)
    m = min(len(port), len(br)); beta = None
    if m > 20:
        var = float(np.var(br[-m:], ddof=1))
        beta = round(float(np.cov(port[-m:], br[-m:], ddof=1)[0,1] / var), 2) if var > 0 else None
    return {"tag": tag, "ic": round(statistics.fmean(ics), 4) if ics else None,
            "rank1": round(100*statistics.fmean(r1), 3) if r1 else None,
            "rank2": round(100*statistics.fmean(r2), 3) if r2 else None,
            "rank3": round(100*statistics.fmean(r3), 3) if r3 else None,
            "top1": {k:v for k,v in p1.items() if k not in ("equity","start")},
            "top3": {k:v for k,v in p3.items() if k not in ("equity","start")},
            "benchmark_pct": round(bench_pct, 2), "top1_beta": beta,
            "top1_minus_bench": round(p1["total_pct"] - bench_pct, 2),
            "top3_minus_bench": round(p3["total_pct"] - bench_pct, 2),
            "rank_monotonic": bool(r1 and r2 and r3 and statistics.fmean(r1) > statistics.fmean(r2) > statistics.fmean(r3)),
            "top1_better_than_top3": bool(p1["ok"] and p3["ok"] and p1["total_pct"] > p3["total_pct"])}


def main() -> int:
    mkt, days, df = build()
    print("rows", len(df), "dates", df["date"].nunique())
    models = ["ridge", "lgbm_reg", "lgbm_rank"]
    preds = {m: [] for m in models}
    for bi, bstart in enumerate(BLOCKS):
        bend = BLOCKS[bi+1] if bi+1 < len(BLOCKS) else "99999999"
        train = df[df["label_end"] < bstart]
        val = df[(df["date"] >= bstart) & (df["date"] < bend)].copy()
        if len(train) < 20000 or val.empty: continue
        Xtr = train[FEATURES].to_numpy(); ytr = train["label"].to_numpy(); Xv = val[FEATURES].to_numpy()
        m = Ridge(alpha=10.0); m.fit(Xtr, ytr); v = val.copy(); v["pred"] = m.predict(Xv); preds["ridge"].append(v)
        lo, hi = np.quantile(ytr, [0.01, 0.99])
        m = LGBMRegressor(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                          subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
        m.fit(Xtr, np.clip(ytr, lo, hi)); v = val.copy(); v["pred"] = m.predict(Xv); preds["lgbm_reg"].append(v)
        tr = train.sort_values("date").copy()
        tr["rel"] = tr.groupby("date")["label"].transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False)).astype(int)
        m = LGBMRanker(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                       subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
        m.fit(tr[FEATURES].to_numpy(), tr["rel"].to_numpy(), group=tr.groupby("date").size().to_numpy())
        v = val.copy(); v["pred"] = m.predict(Xv); preds["lgbm_rank"].append(v)
    oos = {m: pd.concat(v, ignore_index=True) for m, v in preds.items()}
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "protocol": "T close features + T+1 open gap; entry T+1 open, exit T+2 open; hold1; Top1/Top3 only; costs",
           "rows": len(df), "oos": {}, "holdout_2026": {}}
    for m, d in oos.items():
        out["oos"][m] = evaluator(d, mkt, days, m)
    tr = df[df["label_end"] < "20260101"]; ho = df[df["date"] >= "20260101"].copy()
    Xtr = tr[FEATURES].to_numpy(); ytr = tr["label"].to_numpy(); Xv = ho[FEATURES].to_numpy()
    m = Ridge(alpha=10.0); m.fit(Xtr, ytr); v = ho.copy(); v["pred"] = m.predict(Xv); out["holdout_2026"]["ridge"] = evaluator(v, mkt, days, "ridge")
    lo, hi = np.quantile(ytr, [.01, .99])
    m = LGBMRegressor(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                      subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
    m.fit(Xtr, np.clip(ytr, lo, hi)); v = ho.copy(); v["pred"] = m.predict(Xv); out["holdout_2026"]["lgbm_reg"] = evaluator(v, mkt, days, "lgbm_reg")
    tr2 = tr.sort_values("date").copy()
    tr2["rel"] = tr2.groupby("date")["label"].transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False)).astype(int)
    m = LGBMRanker(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                   subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
    m.fit(tr2[FEATURES].to_numpy(), tr2["rel"].to_numpy(), group=tr2.groupby("date").size().to_numpy())
    v = ho.copy(); v["pred"] = m.predict(Xv); out["holdout_2026"]["lgbm_rank"] = evaluator(v, mkt, days, "lgbm_rank")
    cands = []
    for m in models:
        o = out["oos"][m]; h = out["holdout_2026"][m]
        if (o["top1_minus_bench"] > 0 and o["top1_better_than_top3"] and o["rank_monotonic"]
                and h["top1"].get("total_pct", -1) > 0 and h["rank_monotonic"]):
            cands.append(m)
    out["candidates"] = cands
    out["verdict"] = "positive" if cands else "negative"
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:8000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

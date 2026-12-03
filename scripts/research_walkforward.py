#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Walk-forward research: low-turnover Top1, T+1 open -> T+3 open excess.

Pre-specified pipeline (no per-quarter hyperparameter search):
  features at T close -> cross-sectional rank
  label = (open[T+3]/open[T+1]-1) - cross-sectional mean
  expanding-window Ridge, quarterly OOS blocks
  daily Top1, max 1 position, hold to T+3 open, real costs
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
from sklearn.linear_model import Ridge  # noqa: E402

from config.strategy import EXEC_EXIT_MODE, EXEC_STOP_PCT  # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "artifacts" / "walkforward_report.json"
START = "20240102"
FEATURES = ["pct", "log_amount", "turnover", "log_circ", "dist5", "dist20", "dist60",
            "mom5", "mom20", "mom60", "vol20", "vr", "range_pos", "breakout20", "rel5"]
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")


def num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def is_main(code):
    return code.split(".")[0].startswith(MAIN)


def is_st(name):
    return "ST" in (name or "").upper()


def arrays(mkt, days, code, i):
    closes, opens, highs, lows, amts = [], [], [], [], []
    for d in days[max(0, i - 60):i + 1]:
        q = mkt[d].get(code)
        if q is None:
            continue
        closes.append(num(q.get("close"))); opens.append(num(q.get("open")))
        highs.append(num(q.get("high"))); lows.append(num(q.get("low")))
        amts.append(num(q.get("amount")))
    return closes, opens, highs, lows, amts


def main() -> int:
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(d for d in mkt if d >= START)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    rows = []
    for i, day in enumerate(days):
        if i < 61 or i + 3 >= len(days):
            continue
        day_rows = []
        for code, q in mkt[day].items():
            if not is_main(code):
                continue
            name = str((meta.get(code) or {}).get("name") or "")
            if is_st(name):
                continue
            pct = num(q.get("pct_chg")); amount = num(q.get("amount")) / 1e5
            turnover = num(q.get("turnover_rate")); circ = num(q.get("circ_mv")) / 1e4
            if pct >= 9.8 or amount < 2 or not (1 <= turnover <= 25) or circ < 30:
                continue
            closes, opens, highs, lows, amts = arrays(mkt, days, code, i)
            if len(closes) < 61 or len(amts) < 6:
                continue
            close = closes[-1]
            ma5 = sum(closes[-5:]) / 5; ma20 = sum(closes[-20:]) / 20; ma60 = sum(closes[-60:]) / 60
            mom5 = close / closes[-6] - 1; mom20 = close / closes[-21] - 1; mom60 = close / closes[-61] - 1
            rets = [closes[j] / closes[j-1] - 1 for j in range(len(closes) - 20, len(closes)) if closes[j-1]]
            vol20 = statistics.stdev(rets) * 100 if len(rets) > 1 else 0
            prev5 = sum(amts[-6:-1]) / 5
            vr = amts[-1] / prev5 if prev5 > 0 else 0
            hi20 = max(highs[-20:]); lo20 = min(lows[-20:])
            range_pos = (close - lo20) / (hi20 - lo20) if hi20 > lo20 else 0.5
            breakout20 = close / hi20 - 1 if hi20 else 0
            open1 = num(mkt[days[i+1]].get(code, {}).get("open")) if code in mkt[days[i+1]] else 0
            open3 = num(mkt[days[i+3]].get(code, {}).get("open")) if code in mkt[days[i+3]] else 0
            if open1 <= 0 or open3 <= 0:
                continue
            fwd = open3 / open1 - 1
            day_rows.append({"date": day, "code": code, "fwd": fwd,
                             "pct": pct, "log_amount": math.log1p(amount), "turnover": turnover,
                             "log_circ": math.log1p(circ), "dist5": close/ma5 - 1,
                             "dist20": close/ma20 - 1, "dist60": close/ma60 - 1,
                             "mom5": mom5, "mom20": mom20, "mom60": mom60,
                             "vol20": vol20, "vr": vr, "range_pos": range_pos,
                             "breakout20": breakout20, "rel5": mom5})
        if not day_rows:
            continue
        # rel5 用当日横截面均值相对强度
        mean5 = statistics.fmean(r["mom5"] for r in day_rows)
        meanf = statistics.fmean(r["fwd"] for r in day_rows)
        for r in day_rows:
            r["rel5"] = (r["mom5"] - mean5) * 100
            r["label"] = r["fwd"] - meanf
            r["label_end"] = days[i+3]
            rows.append(r)
    df = pd.DataFrame(rows)
    for f in FEATURES:
        df[f] = df.groupby("date")[f].rank(pct=True) * 2 - 1
    df = df.fillna(0.0)
    print("rows", len(df), "dates", df["date"].nunique(), "from", df["date"].min(), "to", df["date"].max())
    # quarterly OOS blocks, expanding train
    block_starts = ["20250101", "20250401", "20250701", "20251001",
                    "20260101", "20260401", "20260701", "20261001"]
    block_starts = [b for b in block_starts if b <= df["date"].max()]
    all_sig = {}
    block_stats = []
    all_ic = []
    all_spreads = []
    for bi, bstart in enumerate(block_starts):
        bend = block_starts[bi+1] if bi+1 < len(block_starts) else "99999999"
        train = df[(df["label_end"] < bstart)]
        val = df[(df["date"] >= bstart) & (df["date"] < bend)]
        if len(train) < 5000 or val.empty:
            continue
        model = Ridge(alpha=10.0)
        model.fit(train[FEATURES].to_numpy(), train["label"].to_numpy())
        val = val.copy(); val["pred"] = model.predict(val[FEATURES].to_numpy())
        ics = []
        for d, g in val.groupby("date"):
            gs = g.sort_values("pred", ascending=False)
            if len(g) >= 10:
                rho = spearmanr(g["pred"], g["label"]).correlation
                if rho == rho:
                    ics.append(float(rho)); all_ic.append(float(rho))
                k = min(5, len(gs) // 2)
                all_spreads.append(float(gs.head(k)["label"].mean() - gs.tail(k)["label"].mean()))
            top = gs.iloc[0]
            sigs = all_sig.get(d, [])
            sigs.append({"code": top["code"], "theme": top["code"], "signal_date": d,
                         "amount_yuan": num(mkt[d].get(top["code"], {}).get("amount")) * 1000})
            all_sig[d] = sigs[:1]
        block_stats.append({"block": [bstart, bend], "n_train": len(train), "n_val": len(val),
                            "ic": round(statistics.fmean(ics), 4) if ics else None,
                            "topk_spread_pct": round(100 * statistics.fmean(all_spreads[-len(ics):]) if ics else 0, 3),
                            "top1_mean_excess_pct": round(100 * statistics.fmean(g.sort_values("pred", ascending=False).iloc[0]["label"] for _, g in val.groupby("date")), 3),
                            "days": val["date"].nunique()})
    # map signal dates to index keys
    day_idx = {d: i for i, d in enumerate(days)}
    signals = {day_idx[d]: v for d, v in all_sig.items() if d in day_idx and v}
    start = min(signals) if signals else 0
    res = simulate(days, mkt, signals, ShortConfig(hold_days=3, capital=1_000_000, max_positions=1,
                                                   per_theme=10, stop_pct=EXEC_STOP_PCT,
                                                   exit_mode=EXEC_EXIT_MODE), start=start, end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1] / curve[0] - 1 if curve else 0
    n = len(curve)
    ann = (1 + total) ** (252 / n) - 1 if n and total > -1 else None
    mdd = min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0])
    # equal-weight candidate benchmark from same dates
    bvals = []
    for d in days[start:]:
        vals = [num(mkt[d][c].get("close")) / num(mkt[days[day_idx[d]-1]].get(c, {}).get("close")) - 1
                for c in mkt[d] if c in mkt[days[day_idx[d]-1]] and num(mkt[days[day_idx[d]-1]][c].get("close")) > 0 and is_main(c)]
        bvals.append(statistics.fmean(vals) if vals else 0)
    bcurve = [1.0]
    for r in bvals:
        bcurve.append(bcurve[-1] * (1 + r))
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "protocol": "T close features -> rank; T+1 open buy, T+3 open sell; expanding Ridge; quarterly OOS; Top1 max1; costs included",
           "period": [days[start] if signals else "", days[-1]], "rows": len(df),
           "features": FEATURES, "blocks": block_stats,
           "ic_mean": round(statistics.fmean(all_ic), 4) if all_ic else None, "ic_days": len(all_ic),
           "top_minus_bottom_pct": round(statistics.fmean(all_spreads) * 100, 3) if all_spreads else None,
           "top1": {"total_pct": round(total * 100, 2), "ann_pct": round(ann * 100, 2) if ann is not None else None,
                     "mdd_pct": round(mdd * 100, 2), "win_pct": round(100 * sum(1 for t in trades if t["ret"] > 0) / len(trades), 2) if trades else None,
                     "n_trades": len(trades), "mean_trade_pct": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None},
           "equal_weight_benchmark_pct": round((bcurve[-1] - 1) * 100, 2) if len(bcurve) > 1 else None,
           "verdict": "positive" if (all_ic and statistics.fmean(all_ic) > 0 and all_spreads and statistics.fmean(all_spreads) > 0 and total > 0) else "negative"}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

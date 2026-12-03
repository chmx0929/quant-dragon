#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Walk-forward v2: longer OOS (2024-2026), 2026 holdout, turnover/cost scenarios.

Pre-specified, no per-scenario tuning:
  label = open[T+3]/open[T+1]-1 - cross-sectional mean
  features = 15 rank features at T close
  expanding Ridge, quarterly blocks from 2024Q1
  Top1 / max1 / hold to T+3 open, costs included
Scenarios: baseline daily, rebalance 3/5 days, confidence z>=0.5/1.0,
cost extra slippage 0/10/20/30 bps. All reported, none selected post-hoc.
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
OUT = ROOT / "artifacts" / "walkforward_v2_report.json"
PRED = ROOT / "artifacts" / "walkforward_v2_predictions.parquet"
START = "20220104"
FEATURES = ["pct", "log_amount", "turnover", "log_circ", "dist5", "dist20", "dist60",
            "mom5", "mom20", "mom60", "vol20", "vr", "range_pos", "breakout20", "rel5"]
MAIN = ("600", "601", "603", "605", "000", "001", "002", "003")
BLOCKS = ["20240101", "20240401", "20240701", "20241001", "20250101", "20250401",
          "20250701", "20251001", "20260101", "20260401", "20260701", "20261001"]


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


def build_rows():
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(d for d in mkt if d >= START)
    meta = pickle.loads((CACHE / "pit_stock_meta.pkl").read_bytes())["stocks"]
    rows = []
    for i, day in enumerate(days):
        if i < 61 or i + 3 >= len(days):
            continue
        day_rows = []
        for code, q in mkt[day].items():
            if not is_main(code) or is_st(str((meta.get(code) or {}).get("name") or "")):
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
            rets = [closes[j] / closes[j-1] - 1 for j in range(len(closes) - 20, len(closes)) if closes[j-1]]
            prev5 = sum(amts[-6:-1]) / 5
            hi20 = max(highs[-20:]); lo20 = min(lows[-20:])
            open1 = num(mkt[days[i+1]].get(code, {}).get("open"))
            open3 = num(mkt[days[i+3]].get(code, {}).get("open"))
            if open1 <= 0 or open3 <= 0:
                continue
            day_rows.append({
                "date": day, "code": code, "fwd": open3 / open1 - 1,
                "pct": pct, "log_amount": math.log1p(amount), "turnover": turnover,
                "log_circ": math.log1p(circ), "dist5": close/ma5 - 1, "dist20": close/ma20 - 1,
                "dist60": close/ma60 - 1, "mom5": close/closes[-6] - 1,
                "mom20": close/closes[-21] - 1, "mom60": close/closes[-61] - 1,
                "vol20": statistics.stdev(rets) * 100 if len(rets) > 1 else 0,
                "vr": amts[-1] / prev5 if prev5 > 0 else 0,
                "range_pos": (close - lo20) / (hi20 - lo20) if hi20 > lo20 else 0.5,
                "breakout20": close / hi20 - 1 if hi20 else 0,
            })
        if not day_rows:
            continue
        m5 = statistics.fmean(r["mom5"] for r in day_rows)
        mf = statistics.fmean(r["fwd"] for r in day_rows)
        for r in day_rows:
            r["rel5"] = (r["mom5"] - m5) * 100
            r["label"] = r["fwd"] - mf
            r["label_end"] = days[i+3]
            rows.append(r)
    df = pd.DataFrame(rows)
    for f in FEATURES:
        df[f] = df.groupby("date")[f].rank(pct=True) * 2 - 1
    return mkt, days, df.fillna(0.0)


def topk_ic(df):
    ics, spreads = [], []
    for _, g in df.groupby("date"):
        if len(g) < 10:
            continue
        gs = g.sort_values("pred", ascending=False)
        rho = spearmanr(gs["pred"], gs["label"]).correlation
        if rho == rho:
            ics.append(float(rho))
        k = min(5, len(gs) // 2)
        spreads.append(float(gs.head(k)["label"].mean() - gs.tail(k)["label"].mean()))
    return {"ic": round(statistics.fmean(ics), 4) if ics else None,
            "topk_pct": round(statistics.fmean(spreads) * 100, 3) if spreads else None,
            "days": len(ics)}


def run_signals(mkt, days, df, dates, tag, extra_bps=0.0):
    sig = {}
    day_idx = {d: i for i, d in enumerate(days)}
    for d in dates:
        g = df[df["date"] == d]
        if g.empty:
            continue
        top = g.sort_values("pred", ascending=False).iloc[0]
        i = day_idx.get(d)
        if i is None:
            continue
        sig[i] = [{"code": top["code"], "theme": top["code"], "signal_date": d,
                   "amount_yuan": num(mkt[d].get(top["code"], {}).get("amount")) * 1000}]
    if not sig:
        return {"ok": False, "tag": tag}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=1,
                                               per_theme=10, stop_pct=EXEC_STOP_PCT,
                                               exit_mode=EXEC_EXIT_MODE, extra_slippage_bps=extra_bps),
                   start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1] / curve[0] - 1 if curve else 0
    n = len(curve)
    ann = (1 + total) ** (252 / n) - 1 if n and total > -1 else None
    mdd = min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0])
    return {"ok": True, "tag": tag, "total_pct": round(total * 100, 2),
            "ann_pct": round(ann * 100, 2) if ann is not None else None,
            "mdd_pct": round(mdd * 100, 2), "n_trades": len(trades),
            "win_pct": round(100 * sum(1 for t in trades if t["ret"] > 0) / len(trades), 2) if trades else None,
            "mean_trade_pct": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "extra_slippage_bps": extra_bps}


def main() -> int:
    mkt, days, df = build_rows()
    print("rows", len(df), "dates", df["date"].nunique(), df["date"].min(), df["date"].max())
    preds = []
    block_stats = []
    for bi, bstart in enumerate(BLOCKS):
        bend = BLOCKS[bi+1] if bi+1 < len(BLOCKS) else "99999999"
        train = df[df["label_end"] < bstart]
        val = df[(df["date"] >= bstart) & (df["date"] < bend)].copy()
        if len(train) < 20000 or val.empty:
            continue
        model = Ridge(alpha=10.0)
        model.fit(train[FEATURES].to_numpy(), train["label"].to_numpy())
        val["pred"] = model.predict(val[FEATURES].to_numpy())
        preds.append(val[["date", "code", "pred", "label", "fwd"]])
        st = topk_ic(val)
        st.update({"block": [bstart, bend], "n_train": len(train), "n_val": len(val)})
        block_stats.append(st)
    oos = pd.concat(preds, ignore_index=True) if preds else pd.DataFrame()
    oos.to_parquet(PRED, index=False)
    all_dates = sorted(oos["date"].unique())
    base = run_signals(mkt, days, oos, all_dates, "baseline_daily")
    reb3 = run_signals(mkt, days, oos, all_dates[::3], "rebalance_3d")
    reb5 = run_signals(mkt, days, oos, all_dates[::5], "rebalance_5d")
    # confidence z >= threshold
    oos["z"] = oos.groupby("date")["pred"].transform(lambda s: (s - s.mean()) / (s.std() or 1))
    topz = oos.sort_values(["date", "pred"], ascending=[True, False]).groupby("date").head(1)
    th05 = run_signals(mkt, days, topz[topz["z"] >= 0.5], sorted(topz[topz["z"] >= 0.5]["date"].unique()), "z_ge_0.5")
    th10 = run_signals(mkt, days, topz[topz["z"] >= 1.0], sorted(topz[topz["z"] >= 1.0]["date"].unique()), "z_ge_1.0")
    # holdout 2026, one model trained <=2025 (no quarterly refit)
    tr = df[df["label_end"] < "20260101"]
    ho = df[df["date"] >= "20260101"].copy()
    model = Ridge(alpha=10.0); model.fit(tr[FEATURES].to_numpy(), tr["label"].to_numpy())
    ho["pred"] = model.predict(ho[FEATURES].to_numpy())
    hold = topk_ic(ho); hold.update(run_signals(mkt, days, ho, sorted(ho["date"].unique()), "holdout_2026"))
    # cost sensitivity baseline
    costs = [run_signals(mkt, days, oos, all_dates, "baseline_daily", bps) for bps in (0, 10, 20, 30)]
    ic = topk_ic(oos)
    positive = bool(ic["ic"] and ic["ic"] > 0 and ic["topk_pct"] and ic["topk_pct"] > 0
                    and base.get("total_pct", -1) > 0 and hold.get("ic", -1) > 0
                    and hold.get("topk_pct", -1) > 0 and hold.get("total_pct", -1) > 0)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "protocol": "expanding Ridge, quarterly OOS 2024-2026; 2026 one-shot holdout; Top1 max1 T+1->T+3 open; costs included",
           "rows": len(df), "oos_rows": len(oos), "period": [days[0], days[-1]],
           "features": FEATURES, "blocks": block_stats,
           "oos": {"ic": ic, "baseline": base, "rebalance_3d": reb3, "rebalance_5d": reb5,
                    "z_ge_0.5": th05, "z_ge_1.0": th10, "cost_sensitivity": costs},
           "holdout_2026": {k: v for k, v in hold.items() if k != "tag"},
           "verdict": "positive" if positive else "negative",
           "notes": ["2024-2026 OOS, not just 2025+", "2026 is a one-shot holdout, no refit",
                     "turnover/cost scenarios are reported, not cherry-picked", "parquet predictions saved for audit"]}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:7000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

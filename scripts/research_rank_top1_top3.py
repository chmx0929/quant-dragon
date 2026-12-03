#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ranking-only test: Top1 vs Top3, several rankers, long OOS + 2026 holdout.

No Top5 strategy, no K-widening. The question is whether the #1 name has
higher forward excess than #2/#3 and whether Top1 earns more than Top3.
"""
from __future__ import annotations

import json
import math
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
from scripts.research_walkforward_v2 import BLOCKS, FEATURES, build_rows  # noqa: E402

OUT = ROOT / "artifacts" / "rank_top1_top3_report.json"


def topn_signals(df, mkt, days, n):
    idx = {d: i for i, d in enumerate(days)}
    sig = {}
    for d, g in df.groupby("date"):
        gs = g.sort_values("pred", ascending=False).head(n)
        i = idx.get(d)
        if i is None:
            continue
        sig[i] = [{"code": r["code"], "theme": r["code"], "signal_date": d,
                   "amount_yuan": float(mkt[d].get(r["code"], {}).get("amount") or 0) * 1000}
                  for _, r in gs.iterrows()]
    return sig


def portfolio(df, mkt, days, n):
    sig = topn_signals(df, mkt, days, n)
    if not sig:
        return {"ok": False}
    res = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000, max_positions=n,
                                                per_theme=10, stop_pct=EXEC_STOP_PCT,
                                                exit_mode=EXEC_EXIT_MODE), start=min(sig), end=len(days))
    curve = res["equity_curve"]; trades = res["trades"]
    total = curve[-1] / curve[0] - 1 if curve else 0
    n_days = len(curve)
    ann = (1 + total) ** (252 / n_days) - 1 if n_days and total > -1 else None
    mdd = min([v / max(curve[:i+1]) - 1 for i, v in enumerate(curve)] or [0])
    rets = [curve[i] / curve[i-1] - 1 for i in range(1, n_days) if curve[i-1] > 0]
    return {"ok": True, "total_pct": round(total * 100, 2),
            "ann_pct": round(ann * 100, 2) if ann is not None else None,
            "mdd_pct": round(mdd * 100, 2), "n_trades": len(trades),
            "win_pct": round(100 * sum(1 for t in trades if t["ret"] > 0) / len(trades), 2) if trades else None,
            "mean_trade_pct": round(100 * statistics.fmean(t["ret"] for t in trades), 3) if trades else None,
            "equity": curve, "trade_rets": [t["ret"] for t in trades], "start": days[min(sig)]}


def beta_vs_bench(curve, mkt, days, start):
    i0 = days.index(start)
    bench = []
    for d in days[i0:]:
        prev = days[days.index(d) - 1]
        rs = []
        for c, q in mkt[d].items():
            if not c.startswith(("600", "601", "603", "605", "000", "001", "002", "003")):
                continue
            if c not in mkt[prev]:
                continue
            a = float(q.get("close") or 0); b = float(mkt[prev][c].get("close") or 0)
            if a > 0 and b > 0:
                rs.append(a / b - 1)
        bench.append(statistics.fmean(rs) if rs else 0)
    port = [curve[i] / curve[i-1] - 1 for i in range(1, len(curve)) if curve[i-1] > 0]
    m = min(len(port), len(bench))
    if m < 20:
        return None, None
    p = np.array(port[-m:]); b = np.array(bench[-m:])
    var = float(np.var(b, ddof=1))
    beta = float(np.cov(p, b, ddof=1)[0, 1] / var) if var > 0 else None
    return beta, round(float(b.sum()) * 100, 2)


def eval_frame(df, mkt, days, tag):
    ics = []
    r1 = []; r2 = []; r3 = []
    for d, g in df.groupby("date"):
        gs = g.sort_values("pred", ascending=False)
        if len(gs) >= 10:
            rho = spearmanr(gs["pred"], gs["label"]).correlation
            if rho == rho:
                ics.append(float(rho))
        if len(gs) >= 3:
            r1.append(float(gs.iloc[0]["label"])); r2.append(float(gs.iloc[1]["label"])); r3.append(float(gs.iloc[2]["label"]))
    p1 = portfolio(df, mkt, days, 1)
    p3 = portfolio(df, mkt, days, 3)
    b1 = beta_vs_bench(p1["equity"], mkt, days, p1["start"]) if p1.get("ok") else (None, None)
    b3 = beta_vs_bench(p3["equity"], mkt, days, p3["start"]) if p3.get("ok") else (None, None)
    out = {"tag": tag, "ic": round(statistics.fmean(ics), 4) if ics else None,
           "rank1_excess_pct": round(100 * statistics.fmean(r1), 3) if r1 else None,
           "rank2_excess_pct": round(100 * statistics.fmean(r2), 3) if r2 else None,
           "rank3_excess_pct": round(100 * statistics.fmean(r3), 3) if r3 else None,
           "top1": {k: v for k, v in p1.items() if k not in ("equity", "trade_rets", "start")},
           "top3": {k: v for k, v in p3.items() if k not in ("equity", "trade_rets", "start")},
           "benchmark_pct": b1[1], "top1_beta": round(b1[0], 2) if b1[0] is not None else None,
           "top3_beta": round(b3[0], 2) if b3[0] is not None else None}
    out["top1_minus_bench_pct"] = round(p1["total_pct"] - b1[1], 2) if p1.get("ok") and b1[1] is not None else None
    out["top3_minus_bench_pct"] = round(p3["total_pct"] - b1[1], 2) if p3.get("ok") and b1[1] is not None else None
    out["rank_monotonic"] = bool(r1 and r2 and r3 and statistics.fmean(r1) > statistics.fmean(r2) > statistics.fmean(r3))
    out["top1_better_than_top3"] = bool(p1.get("ok") and p3.get("ok") and p1["total_pct"] > p3["total_pct"])
    return out


def main() -> int:
    mkt, days, df = build_rows()
    print("rows", len(df), "dates", df["date"].nunique())
    train_all = df.copy()
    model_specs = ["ridge", "lgbm_reg", "lgbm_rank"]
    preds = {m: [] for m in model_specs}
    for bi, bstart in enumerate(BLOCKS):
        bend = BLOCKS[bi+1] if bi+1 < len(BLOCKS) else "99999999"
        train = df[df["label_end"] < bstart]
        val = df[(df["date"] >= bstart) & (df["date"] < bend)].copy()
        if len(train) < 20000 or val.empty:
            continue
        Xtr = train[FEATURES].to_numpy(); ytr = train["label"].to_numpy()
        Xv = val[FEATURES].to_numpy()
        # Ridge
        m = Ridge(alpha=10.0); m.fit(Xtr, ytr)
        v = val.copy(); v["pred"] = m.predict(Xv); v["model"] = "ridge"; preds["ridge"].append(v)
        # LGBM regression on winsorized label
        lo, hi = np.quantile(ytr, [0.01, 0.99])
        m = LGBMRegressor(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                          subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
        m.fit(Xtr, np.clip(ytr, lo, hi))
        v = val.copy(); v["pred"] = m.predict(Xv); v["model"] = "lgbm_reg"; preds["lgbm_reg"].append(v)
        # LGBM ranker, relevance 0..4 by within-date label rank
        tr = train.sort_values("date").copy()
        tr["rel"] = tr.groupby("date")["label"].transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False)).astype(int)
        grp = tr.groupby("date").size().to_numpy()
        m = LGBMRanker(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                       subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
        m.fit(tr[FEATURES].to_numpy(), tr["rel"].to_numpy(), group=grp)
        v = val.copy(); v["pred"] = m.predict(Xv); v["model"] = "lgbm_rank"; preds["lgbm_rank"].append(v)
    oos = {m: pd.concat(v, ignore_index=True) for m, v in preds.items()}
    results = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "protocol": "Top1/Top3 only; same 15 rank features; expanding quarterly OOS 2024-2026; T+1 open -> T+3 open; costs",
               "oos": {}, "holdout_2026": {}}
    for m, d in oos.items():
        results["oos"][m] = eval_frame(d, mkt, days, m)
    # 2026 holdout: train <=2025 once, no refit
    tr = df[df["label_end"] < "20260101"]
    ho = df[df["date"] >= "20260101"].copy()
    Xtr = tr[FEATURES].to_numpy(); ytr = tr["label"].to_numpy(); Xv = ho[FEATURES].to_numpy()
    m = Ridge(alpha=10.0); m.fit(Xtr, ytr); v = ho.copy(); v["pred"] = m.predict(Xv); results["holdout_2026"]["ridge"] = eval_frame(v, mkt, days, "ridge")
    lo, hi = np.quantile(ytr, [0.01, 0.99])
    m = LGBMRegressor(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                      subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
    m.fit(Xtr, np.clip(ytr, lo, hi)); v = ho.copy(); v["pred"] = m.predict(Xv); results["holdout_2026"]["lgbm_reg"] = eval_frame(v, mkt, days, "lgbm_reg")
    tr2 = tr.sort_values("date").copy()
    tr2["rel"] = tr2.groupby("date")["label"].transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False)).astype(int)
    grp = tr2.groupby("date").size().to_numpy()
    m = LGBMRanker(n_estimators=200, learning_rate=0.03, num_leaves=15, min_child_samples=100,
                   subsample=0.8, colsample_bytree=0.8, random_state=42, n_jobs=4, verbosity=-1)
    m.fit(tr2[FEATURES].to_numpy(), tr2["rel"].to_numpy(), group=grp)
    v = ho.copy(); v["pred"] = m.predict(Xv); results["holdout_2026"]["lgbm_rank"] = eval_frame(v, mkt, days, "lgbm_rank")
    # verdict: candidate must beat benchmark, Top1>Top3, rank monotonic, holdout Top1>0
    cands = []
    for m in model_specs:
        o = results["oos"][m]; h = results["holdout_2026"][m]
        if o["top1_minus_bench_pct"] and o["top1_minus_bench_pct"] > 0 and o["top1_better_than_top3"] and o["rank_monotonic"] and h["top1"].get("total_pct", -1) > 0:
            cands.append(m)
    results["candidates"] = cands
    results["verdict"] = "positive" if cands else "negative"
    OUT.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(results, ensure_ascii=False, indent=1)[:8000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Round 6: beta-aware ranking on gated days.

Hypothesis: the metric is *relative* win (stock vs SSE over the same 1 day).
On gated days (strong close + broad breadth) the index tends to mean-revert; high-beta
names then lose relative. So rank = score - lambda * beta, or pick the lowest-beta name
inside the top-K by score.

Output: research/selection_lab/beat_winmax_beta.json
"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor
from quant.backtest.short_horizon import ShortConfig, simulate

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
ROWS = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beat_winmax_beta.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2025H1", "20241231", "20250101", "20250630"),
         ("2025H2", "20250630", "20250701", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]


def main() -> int:
    obj = pickle.loads(ROWS.read_bytes())
    days = list(obj["days"])
    di = {d: i for i, d in enumerate(days)}
    df = pd.DataFrame([r for d in sorted(obj["rows"]) for r in obj["rows"][d]])
    df["signal_date"] = df["signal_date"].astype(str)
    mkt = pickle.loads(CACHE.read_bytes())
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    idxclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}
    breadth = {d: float(np.mean([1.0 if float(q.get("pct_chg") or 0) > 0 else 0.0
                                 for q in mkt[d].values()])) for d in days if d in mkt}
    # 指数日收益 → beta 计算
    iret = {}
    for k, d in enumerate(days):
        if k == 0:
            continue
        c0, c1 = idxclose.get(days[k-1]), idxclose.get(d)
        if c0 and c1:
            iret[d] = c1 / c0 - 1

    def ex1sig(sig_day, code):
        i = di.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i + 1], days[i + 2]
        q0, q1 = (mkt.get(ed) or {}).get(code), (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            e, x = float(q0["open"]), float(q1["open"])
            return (x / e - 1) - (idxopen[xd] / idxopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    df["ex1"] = [ex1sig(d, str(c)) for d, c in zip(df.signal_date, df.code)]
    df["breadth"] = df.signal_date.map(breadth)

    # beta: 60 交易日内 stock return 对 index return 的回归斜率
    cache_beta = {}

    def beta_of(code, day):
        key = (code, day)
        if key in cache_beta:
            return cache_beta[key]
        i = di.get(day)
        if i is None or i < 61:
            cache_beta[key] = np.nan
            return np.nan
        xs, ys = [], []
        for j in range(i - 59, i + 1):
            d0, d1 = days[j - 1], days[j]
            q0, q1 = (mkt.get(d0) or {}).get(code), (mkt.get(d1) or {}).get(code)
            if not q0 or not q1 or d1 not in iret:
                continue
            try:
                r = float(q1["close"]) / float(q0["close"]) - 1
            except (KeyError, TypeError, ValueError):
                continue
            xs.append(iret[d1]); ys.append(r)
        if len(xs) < 30:
            cache_beta[key] = np.nan
        else:
            x = np.array(xs); y = np.array(ys)
            v = np.var(x)
            cache_beta[key] = float(np.cov(x, y)[0, 1] / v) if v > 0 else np.nan
        return cache_beta[key]

    df["beta"] = [beta_of(str(c), d) for d, c in zip(df.signal_date, df.code)]
    print(f"[beta] coverage {df.beta.notna().mean():.1%}, median {df.beta.median():.2f}")

    VARIANTS = [(f"V5_s{sd}", None, None) for sd in (7, 11, 23)]
    VARIANTS += [(f"V5_s{sd}_betaPen", "pen", 0.5) for sd in (7, 11)]
    VARIANTS += [(f"V5_s{sd}_top3lowBeta", "top", 3) for sd in (7, 11)]

    results = []
    for tag, mode, param in VARIANTS:
        import re as _re
        seed = int(_re.search(r"_s(\d+)", tag).group(1))
        pieces = []
        for fname, tr_end, ts, te in FOLDS:
            tr = df[(df.signal_date <= tr_end) & df.ex1.notna()]
            te_df = df[(df.signal_date >= ts) & (df.signal_date <= te)].copy()
            m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15,
                              min_child_samples=50, reg_lambda=10, subsample=.8,
                              colsample_bytree=.8, random_state=seed, n_jobs=2, verbosity=-1)
            m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
            te_df["score"] = m.predict(te_df[V5].astype(float).values)
            pieces.append(te_df[["signal_date", "code", "theme", "score", "idx_pct",
                                 "breadth", "amount_yuan", "beta"]])
        t = pd.concat(pieces, ignore_index=True)
        t = t[(t.score > 0) & (t.idx_pct > 0.5) & (t.breadth > 0.55)].copy()
        if mode == "pen":
            t["rank_key"] = t.score - param * t.beta.fillna(t.beta.median())
        elif mode == "top":
            t["rank_key"] = t.score
        else:
            t["rank_key"] = t.score
        sig = {}
        for day, g in t.groupby("signal_date"):
            if mode == "top":
                topk = g.sort_values("score", ascending=False).head(int(param))
                r = topk.sort_values("beta").iloc[0]
            else:
                r = g.sort_values("rank_key", ascending=False).iloc[0]
            sig[di[day]] = [{"code": r["code"], "theme": r["theme"], "signal_date": day,
                             "amount_yuan": float(r.get("amount_yuan") or 0)}]
        out = simulate(days, mkt, sig, ShortConfig(hold_days=1, capital=1_000_000, max_positions=1,
                                                   per_theme=1, stop_pct=0.0, exit_mode="open"))
        rows = []
        for tr_ in out["trades"]:
            ed, xd = str(tr_.get("entry_date")), str(tr_.get("exit_date"))
            ex = float(tr_["exit_price"]) / float(tr_["entry_price"]) - 1 - (idxopen[xd] / idxopen[ed] - 1)
            rows.append((str(tr_.get("signal_date")), ex))
        ex = np.array([r[1] for r in rows])
        folds = {}
        for f_, _, ts2, te2 in FOLDS:
            s2 = [e for d, e in rows if ts2 <= d <= te2]
            if s2:
                folds[f_] = round(float((np.array(s2) > 0).mean() * 100), 1)
        results.append({"variant": tag, "n": len(ex), "ex_win": round(float((ex > 0).mean() * 100), 1),
                        "cum": round(float((1 + ex / 3).prod() - 1) * 100, 2), "per_fold": folds})
        print(f"{tag:22s} n={len(ex):3d} ex_win={results[-1]['ex_win']:5.1f}% {folds}")

    OUT.write_text(json.dumps({"generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
                               "results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

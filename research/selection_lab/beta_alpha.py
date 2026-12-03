#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""低吸策略 vs 上证：到底有没有吃到 beta / alpha（2024-2026 扩样本）。

输出：单笔超额均值/标准差/t 值、相对胜率、绝对累计、同期上证、买入持有上证。
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
HIST = ROOT / "research/selection_lab/llm_deep_v2/rows_hist.pkl"
PROD = ROOT / "research/selection_lab/rows_prod.pkl"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/beta_alpha.json"
V5 = ["dist20", "ma20_abs", "lnamt", "vr", "pct", "mom3", "ret5", "close_pos", "heat",
      "rel_pct", "turnover", "lncirc", "atr_pct", "gap", "idx_pct", "regime_up",
      "regime_down", "c3_rank"]
FOLDS = [("2024", "20231231", "20240101", "20241231"),
         ("2025", "20241231", "20250101", "20251231"),
         ("2026", "20251231", "20260101", "20261127")]
COST = 0.0026


def main() -> int:
    h = pickle.loads(HIST.read_bytes())
    hd = [str(x) for x in h["days"]]
    hrows = []
    for k, lst in h["pt1"].items():
        for r in lst:
            x = dict(r); x["signal_date"] = hd[k]; hrows.append(x)
    dh = pd.DataFrame(hrows)
    p = pickle.loads(PROD.read_bytes())
    pd_days = [str(x) for x in p["days"]]
    di = {d: i for i, d in enumerate(pd_days)}
    prows = []
    for k, lst in p["rows"].items():
        d = pd_days[int(k)]
        for r in lst:
            x = dict(r); x["signal_date"] = d; prows.append(x)
    dp = pd.DataFrame(prows)
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    dmi = {x: i for i, x in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date="20220101", end_date="20261127").sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    iclose = {str(r["trade_date"]): float(r["close"]) for _, r in idx.iterrows()}

    def ex1(sig_day, code):
        i = dmi.get(sig_day)
        if i is None or i + 2 >= len(days):
            return np.nan
        ed, xd = days[i+1], days[i+2]
        q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
        if not q0 or not q1:
            return np.nan
        try:
            return (float(q1["open"])/float(q0["open"]) - 1) - (iopen[xd]/iopen[ed] - 1)
        except (KeyError, TypeError, ValueError):
            return np.nan

    dh["ex1"] = [ex1(d, str(c)) for d, c in zip(dh.signal_date, dh.code)]
    dp["ex1"] = [ex1(d, str(c)) for d, c in zip(dp.signal_date, dp.code)]

    trades = []
    for fname, tr_end, ts, te in FOLDS:
        tr = dh[(dh.signal_date <= tr_end) & dh.ex1.notna()]
        te_df = dp[(dp.signal_date >= ts) & (dp.signal_date <= te)].copy()
        if len(tr) < 300 or te_df.empty:
            continue
        m = LGBMRegressor(n_estimators=300, learning_rate=.025, num_leaves=15, min_child_samples=50,
                          reg_lambda=10, subsample=.8, colsample_bytree=.8, random_state=7,
                          n_jobs=2, verbosity=-1)
        m.fit(tr[V5].astype(float).values, tr["ex1"].astype(float).values)
        te_df["score"] = m.predict(te_df[V5].astype(float).values)
        sub = te_df[te_df.score > 0]
        for day, g in sub.groupby("signal_date"):
            g = g.sort_values("score", ascending=False).head(1)
            r = g.iloc[0]
            i = di[day]
            if i + 2 >= len(pd_days):
                continue
            ed, xd = pd_days[i+1], pd_days[i+2]
            q0 = (mkt.get(ed) or {}).get(r["code"]); q1 = (mkt.get(xd) or {}).get(r["code"])
            if not q0 or not q1:
                continue
            try:
                a = float(q1["open"])/float(q0["open"]) - 1 - COST
                ir = iopen[xd]/iopen[ed] - 1
            except (KeyError, TypeError, ValueError):
                continue
            trades.append({"date": day, "code": r["code"], "abs": a, "idx": ir, "ex": a - ir})
    n = len(trades)
    abs_r = np.array([t["abs"] for t in trades])
    idx_r = np.array([t["idx"] for t in trades])
    ex = abs_r - idx_r
    sd = float(ex.std(ddof=1))
    tstat = float(ex.mean()/(sd/np.sqrt(n))) if n else 0
    # 同期指数（逐笔窗口复合）与买入持有
    idx_comp = float((1+idx_r).prod() - 1)
    abs_comp = float((1+abs_r).prod() - 1)
    bh = iclose.get("20261127", 0)/iclose.get("20240102", 1) - 1
    res = {
        "n": n,
        "abs_mean_pct": round(float(abs_r.mean()*100), 4),
        "ex_mean_pct": round(float(ex.mean()*100), 4),
        "ex_sd_pct": round(sd*100, 3),
        "ex_t": round(tstat, 2),
        "ex_win_pct": round(float((ex > 0).mean()*100), 1),
        "abs_win_pct": round(float((abs_r > 0).mean()*100), 1),
        "cum_abs_pct": round(abs_comp*100, 2),
        "cum_idx_same_windows_pct": round(idx_comp*100, 2),
        "buy_hold_sse_2024_2026_pct": round(bh*100, 2),
    }
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

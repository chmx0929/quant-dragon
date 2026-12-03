#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重建第二步：用 IC 显著的因子做多空/多头组合，看能否打赢上证。

因子（全部来自 IC 表，方向按 IC 符号）：
  rev20 = -ret20、rev60 = -dist_ma60、rev5 = -ret5
  lowturn = -turnover、lowvol = -vol20、small = -lnamt

组合：每 5 个交易日调仓，等权持有前 N 只；T+1 开盘买、持有 5 日开盘卖；单边 13bp。
输出：research/rebuild/portfolio_test.json
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/portfolio_test.json"
START, END = "20240101", "20261127"
import os
HOLD = int(os.environ.get("HOLD", "5"))
TOPN = int(os.environ.get("TOPN", "10"))
COST = float(os.environ.get("COST", "0.0013"))


def rank_pct(x):
    n = np.sum(np.isfinite(x))
    if n < 50:
        return np.full_like(x, np.nan)
    order = np.argsort(np.where(np.isfinite(x), x, np.inf))
    r = np.full_like(x, np.nan, dtype=float)
    r[order[:n]] = np.arange(n) / max(n - 1, 1)
    return r


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = [d for d in sorted(mkt) if START <= d <= END]
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); T = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan); C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            T[i, j] = float(q.get("turnover_rate") or np.nan)
    ret1 = np.full_like(C, np.nan)
    ret1[1:] = C[1:] / C[:-1] - 1
    vol20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        vol20[i] = np.nanstd(ret1[i-20:i], axis=0)
    ret5 = np.full_like(C, np.nan); ret20 = np.full_like(C, np.nan)
    ret5[5:] = C[5:] / C[:-5] - 1
    ret20[20:] = C[20:] / C[:-20] - 1
    print(f"[data] {n_d}x{n_c}")

    eq = 1.0
    curve = []
    for i in range(25, n_d - HOLD - 2, HOLD):
        ok = np.isfinite(C[i]) & np.isfinite(ret20[i]) & np.isfinite(T[i]) & np.isfinite(vol20[i]) & np.isfinite(A[i])
        ok &= (A[i] > 5e7) & (C[i] > 2)
        if ok.sum() < 100:
            continue
        r_rev20 = 1 - rank_pct(np.where(ok, ret20[i], np.nan))
        r_rev5 = 1 - rank_pct(np.where(ok, ret5[i], np.nan))
        r_lowturn = 1 - rank_pct(np.where(ok, T[i], np.nan))
        r_lowvol = 1 - rank_pct(np.where(ok, vol20[i], np.nan))
        r_small = 1 - rank_pct(np.where(ok, np.log1p(A[i]/1e8), np.nan))
        score = np.nanmean(np.vstack([r_rev20, r_rev5, r_lowturn, r_lowvol, r_small]), axis=0)
        score = np.where(ok, score, np.nan)
        idx = np.argsort(-np.nan_to_num(score, nan=-1))[:TOPN]
        idx = [j for j in idx if ok[j]]
        if not idx:
            continue
        rets = []
        for j in idx:
            e = O[i+1, j]; x = O[i+1+HOLD, j]
            if not (np.isfinite(e) and np.isfinite(x)) or e <= 0:
                continue
            rets.append(x / e - 1 - 2 * COST)
        if not rets:
            continue
        r = float(np.mean(rets))
        eq *= (1 + r)
        curve.append({"date": days[i], "ret": r, "eq": eq})
    # 指数来自 Tushare（与股票矩阵不同口径，单独算）
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    i0 = float(idx.iloc[0]["open"]); i1 = float(idx.iloc[-1]["close"])
    bh = i1/i0 - 1
    rets = np.array([c["ret"] for c in curve])
    peak = 1.0; mdd = 0.0
    for c in curve:
        peak = max(peak, c["eq"]); mdd = max(mdd, (peak - c["eq"]) / peak)
    res = {"hold": HOLD, "topn": TOPN, "cost": COST, "n_rebalances": len(curve), "cum_pct": round((eq - 1) * 100, 2),
           "mean_pct": round(float(rets.mean() * 100), 3),
           "win_pct": round(float((rets > 0).mean() * 100), 1),
           "mdd_pct": round(mdd * 100, 2),
           "sse_buy_hold_pct": round(bh * 100, 2),
           "excess_vs_sse_pp": round((eq - 1 - bh) * 100, 2)}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

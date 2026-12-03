#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""重建第二步 v2：加入可交易性、行业分散、按实际换手计成本，并做样本外（2022-2023）。

用法：python research/rebuild/portfolio_v2.py --start 20240101 --end 20261127 --hold 20 --topn 20
"""
from __future__ import annotations
import argparse, json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
IND = ROOT / "research/selection_lab/industry_map.pkl"
COST_ONE = 0.0013


def rank_pct(x):
    n = np.sum(np.isfinite(x))
    if n < 50:
        return np.full_like(x, np.nan)
    order = np.argsort(np.where(np.isfinite(x), x, np.inf))
    r = np.full_like(x, np.nan, dtype=float)
    r[order[:n]] = np.arange(n) / max(n - 1, 1)
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default="20261127")
    ap.add_argument("--hold", type=int, default=20)
    ap.add_argument("--topn", type=int, default=20)
    ap.add_argument("--max-per-ind", type=int, default=2)
    ap.add_argument("--no-ind", action="store_true")
    a = ap.parse_args()

    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    ind = pickle.loads(IND.read_bytes())
    days = [d for d in sorted(mkt) if a.start <= d <= a.end]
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
    ind_of = [ind.get(c, "NA") for c in codes]
    print(f"[data] {n_d}x{n_c}")

    eq = 1.0; curve = []; prev = set(); turnover_sum = 0.0
    for i in range(25, n_d - a.hold - 2, a.hold):
        ok = (np.isfinite(C[i]) & np.isfinite(ret20[i]) & np.isfinite(T[i])
              & np.isfinite(vol20[i]) & np.isfinite(A[i]))
        ok &= (A[i] > 5e7) & (C[i] > 2)
        # 可交易性：次日开盘涨幅 < 9.5%（近似非涨停）+ 开盘价存在
        pre = C[i]
        open_ok = np.isfinite(O[i+1]) & (O[i+1] < pre * 1.095)
        ok &= open_ok
        if ok.sum() < 100:
            continue
        import os
        _fac = set((os.environ.get("FACTORS") or "rev20,rev5,turn,vol,small").split(","))
        parts = []
        if "rev20" in _fac:
            parts.append(1 - rank_pct(np.where(ok, ret20[i], np.nan)))
        if "rev5" in _fac:
            parts.append(1 - rank_pct(np.where(ok, ret5[i], np.nan)))
        if "turn" in _fac:
            parts.append(1 - rank_pct(np.where(ok, T[i], np.nan)))
        if "vol" in _fac:
            parts.append(1 - rank_pct(np.where(ok, vol20[i], np.nan)))
        if "small" in _fac:
            parts.append(1 - rank_pct(np.where(ok, np.log1p(A[i]/1e8), np.nan)))
        score = np.nanmean(np.vstack(parts), axis=0)
        score = np.where(ok, score, np.nan)
        order = np.argsort(-np.nan_to_num(score, nan=-1))
        picked = []
        per_ind = defaultdict(int)
        for j in order:
            if not ok[j] or score[j] != score[j]:
                continue
            s = ind_of[j]
            if not a.no_ind and per_ind[s] >= a.max_per_ind:
                continue
            per_ind[s] += 1
            picked.append(j)
            if len(picked) >= a.topn:
                break
        if not picked:
            continue
        rets = []
        for j in picked:
            e = O[i+1, j]; x = O[i+1+a.hold, j]
            if not (np.isfinite(e) and np.isfinite(x)) or e <= 0:
                continue
            rets.append(x / e - 1)
        if not rets:
            continue
        gross = float(np.mean(rets))
        now = set(picked)
        turn = len(now ^ prev) / max(len(now | prev), 1) if prev else 1.0
        prev = now
        cost = 2 * COST_ONE * turn
        turnover_sum += turn
        r = gross - cost
        eq *= (1 + r)
        curve.append({"date": days[i], "ret": r, "gross": gross, "turn": turn, "eq": eq})
    if not curve:
        print("no trades"); return 2
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    bh = float(idx.iloc[-1]["close"]) / float(idx.iloc[0]["open"]) - 1
    rets = np.array([c["ret"] for c in curve])
    peak = 1.0; mdd = 0.0
    for c in curve:
        peak = max(peak, c["eq"]); mdd = max(mdd, (peak - c["eq"]) / peak)
    res = {"start": a.start, "end": a.end, "hold": a.hold, "topn": a.topn,
           "max_per_ind": a.max_per_ind, "no_ind": a.no_ind,
           "n_rebalances": len(curve), "cum_pct": round((eq-1)*100, 2),
           "mean_pct": round(float(rets.mean()*100), 3),
           "win_pct": round(float((rets > 0).mean()*100), 1),
           "mdd_pct": round(mdd*100, 2),
           "avg_turnover": round(turnover_sum/len(curve), 2),
           "sse_buy_hold_pct": round(bh*100, 2),
           "excess_vs_sse_pp": round((eq-1-bh)*100, 2)}
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

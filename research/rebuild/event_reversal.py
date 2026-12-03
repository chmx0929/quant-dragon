#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件研究 v2：短周期反转类事件（2022-2026），看 1-4 日超额。

E1 单日大跌：今日 pct <= -5%，且未跌停（>-9.5%），次日开盘买
E2 首板后低开：昨日首板、今日开盘 <= 昨收×0.99，开盘买
E3 两日累计跌 >= 8%，次日开盘买
E4 首板后缩量回调：首板后第 2 日跌 0~5% 且缩量，次日开盘买
输出：research/rebuild/event_reversal.json
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_reversal.json"


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    P = np.full((n_d, n_c), np.nan); O = np.full((n_d, n_c), np.nan)
    C = np.full((n_d, n_c), np.nan); A = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            P[i, j] = float(q.get("pct_chg") or np.nan)
            O[i, j] = float(q.get("open") or np.nan)
            C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
    limit = np.zeros((n_d, n_c), dtype=bool)
    for j, c in enumerate(codes):
        thr = 19.8 if (c.startswith("30") or c.startswith("68")) else 9.8
        limit[:, j] = np.nan_to_num(P[:, j], nan=0.0) >= thr
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    def stats(mask_by_day, h):
        recs = []
        for i, js in mask_by_day.items():
            if i + 1 + h >= n_d:
                continue
            ed, xd = days[i+1], days[i+1+h]
            if ed not in iopen or xd not in iopen:
                continue
            ir = iopen[xd]/iopen[ed] - 1
            for j in js:
                e = O[i+1, j]; x = O[i+1+h, j]
                if not (np.isfinite(e) and np.isfinite(x)) or e <= 0:
                    continue
                recs.append((days[i], x/e - 1 - ir))
        if not recs:
            return None
        ex = np.array([r[1] for r in recs])
        by = {}
        for d, e in recs:
            by.setdefault(d[:4], []).append(e)
        return {"n": len(ex), "win": round(float((ex > 0).mean()*100), 1),
                "mean": round(float(ex.mean()*100), 3),
                "by_year": {y: {"n": len(v), "win": round(float((np.array(v) > 0).mean()*100), 1),
                                "mean": round(float(np.mean(v)*100), 3)} for y, v in sorted(by.items())}}

    with np.errstate(invalid="ignore"):
        events = {
            "E1_单日大跌": {i: list(np.where((P[i] <= -5) & (P[i] > -9.5) & ~limit[i])[0]) for i in range(2, n_d)},
            "E2_首板次日低开": {i: list(np.where(limit[i-1] & (O[i] < C[i-1]*0.99))[0]) for i in range(2, n_d)},
            "E3_两日累跌8%": {i: list(np.where((P[i] + P[i-1] <= -8) & ~limit[i])[0]) for i in range(2, n_d)},
            "E4_首板后缩量回调": {i: list(np.where(limit[i-2] & (P[i] < 0) & (P[i] > -5) &
                                                    (A[i] < 0.8*np.nanmean(A[i-3:i], axis=0)))[0])
                                  for i in range(3, n_d)},
        }
    res = {}
    for name, m in events.items():
        res[name] = {f"h{h}": stats(m, h) for h in (1, 2, 3, 4)}
        h1 = res[name]["h1"]
        print(f"{name}: " + (f"h1 n={h1['n']} win={h1['win']}% mean={h1['mean']}%" if h1 else "no data"))
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

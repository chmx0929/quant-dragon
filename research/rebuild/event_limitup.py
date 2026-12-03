#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事件研究：首板（涨停）次日的 1-4 日超额，2022-2026。

首板判定：当日涨幅 >= 板（主板 9.8%，创业板/科创板 19.8%），且前一日未涨停。
入场：T+1 开盘；出场：T+1+h 开盘；超额 = 个股 − 上证。
输出：research/rebuild/event_limitup.json
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/event_limitup.json"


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
    first = limit.copy()
    first[1:] &= ~limit[:-1]
    print(f"[limit] 首板事件数 {int(first.sum())}")
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    res = {}
    for h in (1, 2, 3, 4):
        recs = []
        for i in range(2, n_d - h - 1):
            js = np.where(first[i])[0]
            if len(js) == 0:
                continue
            ed, xd = days[i+1], days[i+1+h]
            if ed not in iopen or xd not in iopen:
                continue
            ir = iopen[xd]/iopen[ed] - 1
            for j in js:
                e = O[i+1, j]; x = O[i+1+h, j]
                if not (np.isfinite(e) and np.isfinite(x)) or e <= 0:
                    continue
                r = x/e - 1
                recs.append((days[i], codes[j], r - ir, A[i, j]/max(C[i, j], 1e-9)))
        if not recs:
            continue
        ex = np.array([r[2] for r in recs])
        by = {}
        for d, c, e, amt in recs:
            by.setdefault(d[:4], []).append(e)
        res[f"h{h}"] = {"n": len(ex), "ex_win": round(float((ex > 0).mean()*100), 1),
                        "ex_mean": round(float(ex.mean()*100), 3),
                        "by_year": {y: {"n": len(v), "win": round(float((np.array(v) > 0).mean()*100), 1),
                                        "mean": round(float(np.mean(v)*100), 3)}
                                    for y, v in sorted(by.items())}}
        print(f"h{h}: n={len(ex)} win={res[f'h{h}']['ex_win']}% mean={res[f'h{h}']['ex_mean']}%")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1)[:1500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

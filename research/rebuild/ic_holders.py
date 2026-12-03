#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""股东户数变化（筹码集中度）IC：户数下降通常利好。

构造：每只股票最近一次披露的 holder_num，与其上一次披露比较，得到变化率；
按披露日（ann_date）之后 N 日生效，避免未来函数（用 ann_date 当天起算）。
输出：research/rebuild/ic_holders.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/ic_holders.json"


def rankdata(a):
    n = len(a); order = np.argsort(a); r = np.empty(n); r[order] = np.arange(1, n+1, dtype=float)
    s = a[order]; i = 0
    while i < n:
        j = i
        while j + 1 < n and s[j+1] == s[i]:
            j += 1
        if j > i:
            r[order[i:j+1]] = (i + j + 2)/2.0
        i = j + 1
    return r


def spearman(x, y):
    rx, ry = rankdata(x), rankdata(y)
    rx = rx - rx.mean(); ry = ry - ry.mean()
    d = np.sqrt((rx**2).sum()*(ry**2).sum())
    return float((rx*ry).sum()/d) if d > 0 else np.nan


def main() -> int:
    best = None
    for p in (ROOT / "data" / "alt").glob("holdernumber_*.pkl"):
        m = re.fullmatch(r"holdernumber_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    hn = pickle.loads(best[1].read_bytes())
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    # 每只股票的历史披露序列
    hist = {}
    for d in sorted(hn):
        for c, v in hn[d].items():
            hist.setdefault(c, []).append((d, float(v.get("holder_num") or 0)))
    # 建每日变化率（最近一次 vs 上一次）
    chg = {}
    for c, seq in hist.items():
        seq.sort()
        for k in range(1, len(seq)):
            d, cur = seq[k]
            prev = seq[k-1][1]
            if prev > 0 and cur > 0:
                chg.setdefault(d, {})[c] = cur/prev - 1
    res = {}
    for h in (5, 10, 20):
        ics, by = [], {}
        for d, row in chg.items():
            i = di.get(d)
            if i is None or d < "20240101" or i + 1 + h >= len(days):
                continue
            ed, xd = days[i+1], days[i+1+h]
            xs, ys = [], []
            for c, v in row.items():
                q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                if not q0 or not q1:
                    continue
                try:
                    r = float(q1["open"])/float(q0["open"]) - 1
                except (KeyError, TypeError, ValueError):
                    continue
                if np.isfinite(r):
                    xs.append(v); ys.append(r)
            if len(xs) < 100:
                continue
            ic = spearman(np.array(xs), np.array(ys))
            if ic == ic:
                ics.append(ic); by.setdefault(d[:4], []).append(ic)
        if len(ics) < 50:
            continue
        a = np.array(ics)
        res[f"holder_chg_h{h}"] = {"n_days": len(a), "ic": round(float(a.mean()), 4),
                                   "t": round(float(a.mean()/(a.std(ddof=1)/np.sqrt(len(a)))), 2),
                                   "by_year": {y: round(float(np.mean(v)), 4) for y, v in sorted(by.items())}}
        print(f"holder_chg_h{h}: IC={res[f'holder_chg_h{h}']['ic']} t={res[f'holder_chg_h{h}']['t']} {res[f'holder_chg_h{h}']['by_year']}")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""另类数据 IC：资金流(lg)、龙虎榜(net_rate)、融资余额变化、筹码(winner_rate)，2024-2026。

对 T+1→T+1+h 开盘收益算日度截面 Rank IC。
输出：research/rebuild/ic_alt.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/ic_alt.json"


def load(pre):
    best = None
    for p in (ROOT / "data" / "alt").glob(pre + "_*.pkl"):
        m = re.fullmatch(pre + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def rankdata(a):
    n = len(a); order = np.argsort(a)
    r = np.empty(n); r[order] = np.arange(1, n + 1, dtype=float)
    s = a[order]; i = 0
    while i < n:
        j = i
        while j + 1 < n and s[j+1] == s[i]:
            j += 1
        if j > i:
            r[order[i:j+1]] = (i + j + 2) / 2.0
        i = j + 1
    return r


def spearman(x, y):
    rx, ry = rankdata(x), rankdata(y)
    rx = rx - rx.mean(); ry = ry - ry.mean()
    d = np.sqrt((rx**2).sum() * (ry**2).sum())
    return float((rx*ry).sum()/d) if d > 0 else np.nan


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    flow, margin, lhb, cyq = load("flow"), load("margin"), load("lhb"), load("cyq")
    feats = {}
    # 构建逐日因子表 {date: {code: value}}
    lg = {d: {c: v.get("lg") for c, v in rec.items()} for d, rec in flow.items()}
    feats["lg"] = lg
    feats["lhb_net_rate"] = {d: {c: v.get("net_rate") for c, v in rec.items()} for d, rec in lhb.items()}
    feats["winner_rate"] = {d: {c: v.get("winner_rate") for c, v in rec.items()} for d, rec in cyq.items()}
    # 融资余额 5 日变化
    mdays = sorted(margin)
    mchg = {}
    for i, d in enumerate(mdays):
        if i < 5:
            continue
        prev = margin[mdays[i-5]]
        cur = margin[d]
        row = {}
        for c, v in cur.items():
            p0 = (prev.get(c) or {}).get("rzye")
            if p0 and v.get("rzye"):
                row[c] = float(v["rzye"])/float(p0) - 1
        mchg[d] = row
    feats["margin_chg5"] = mchg
    # 筹码集中度：(cost_85 - cost_15)/weight_avg
    conc = {}
    for d, rec in cyq.items():
        row = {}
        for c, v in rec.items():
            try:
                w = float(v["weight_avg"])
                row[c] = (float(v["cost_85"]) - float(v["cost_15"]))/w if w > 0 else np.nan
            except (KeyError, TypeError, ValueError):
                continue
        conc[d] = row
    feats["cyq_conc"] = conc

    res = {}
    for name, table in feats.items():
        for h in (1, 3, 5):
            ics, by = [], {}
            for i, d in enumerate(days):
                if d < "20240101" or i + 1 + h >= len(days):
                    continue
                row = table.get(d)
                if not row:
                    continue
                ed, xd = days[i+1], days[i+1+h]
                xs, ys = [], []
                for c, val in row.items():
                    if val is None or not np.isfinite(float(val)):
                        continue
                    q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                    if not q0 or not q1:
                        continue
                    try:
                        r = float(q1["open"])/float(q0["open"]) - 1
                    except (KeyError, TypeError, ValueError):
                        continue
                    if not np.isfinite(r):
                        continue
                    xs.append(float(val)); ys.append(r)
                if len(xs) < 200:
                    continue
                ic = spearman(np.array(xs), np.array(ys))
                if ic == ic:
                    ics.append(ic); by.setdefault(d[:4], []).append(ic)
            if len(ics) < 100:
                continue
            a = np.array(ics)
            res[f"{name}_h{h}"] = {"n_days": len(a), "ic": round(float(a.mean()), 4),
                                   "t": round(float(a.mean()/(a.std(ddof=1)/np.sqrt(len(a)))), 2),
                                   "by_year": {y: round(float(np.mean(v)), 4) for y, v in sorted(by.items())}}
            print(f"{name}_h{h}: IC={res[f'{name}_h{h}']['ic']} t={res[f'{name}_h{h}']['t']} {res[f'{name}_h{h}']['by_year']}")
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

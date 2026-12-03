#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""概念/板块结构特征 IC（2024-2026）：题材热度、题材内排名、龙头/中军、均线结构、量比。

题材归属：kpl_by_code（逐日，2024-01~2026-10）
输出：research/rebuild/ic_theme.json
"""
from __future__ import annotations
import json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
KPL = ROOT / "data/backtest/cache/kpl_by_code_20240102_20261009.pkl"
THS = ROOT / "data/backtest/cache/ths_narrow_739.pkl"
OUT = ROOT / "research/rebuild/ic_theme.json"


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    kpl = pickle.loads(KPL.read_bytes())
    ths = pickle.loads(THS.read_bytes())
    # 全市场题材归属（静态会员表）：只保留 >=10 只的主题，避免碎片
    code_themes = defaultdict(list)
    for t, cs in ths.items():
        cs = [c for c in cs if c in set()]
        if len(cs) < 10:
            continue
        for c in cs:
            code_themes[c].append(t)
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    P = np.full((n_d, n_c), np.nan); A = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan); C[i, j] = float(q.get("close") or np.nan)
            P[i, j] = float(q.get("pct_chg") or np.nan); A[i, j] = float(q.get("amount") or np.nan) * 1000
    ma5 = np.full_like(C, np.nan); ma20 = np.full_like(C, np.nan); ma60 = np.full_like(C, np.nan)
    for i in range(5, n_d):
        ma5[i] = np.nanmean(C[i-5:i], axis=0)
    for i in range(20, n_d):
        ma20[i] = np.nanmean(C[i-20:i], axis=0)
    for i in range(60, n_d):
        ma60[i] = np.nanmean(C[i-60:i], axis=0)
    ret5 = np.full_like(C, np.nan); ret5[5:] = C[5:]/C[:-5] - 1
    vr5 = np.full_like(C, np.nan)
    for i in range(5, n_d):
        vr5[i] = A[i]/np.nanmean(A[i-5:i], axis=0)
    # 周线/月线：用 5 日/20 日均线斜率近似
    slope5 = np.full_like(C, np.nan); slope5[5:] = ma5[5:]/ma5[:-5] - 1
    slope20 = np.full_like(C, np.nan); slope20[20:] = ma20[20:]/ma20[:-20] - 1

    # 每日题材热度（全市场会员，按涨超 5% 的占比）
    heat = {}
    for i, d in enumerate(days):
        if d < "20240101":
            continue
        hh = {}
        for t, cs in ths.items():
            if len(cs) < 10:
                continue
            js = [ci[c] for c in cs if c in ci]
            if len(js) < 10:
                continue
            p = P[i, js]
            ok = np.isfinite(p)
            if ok.sum() < 10:
                continue
            hh[t] = float(np.mean(p[ok] >= 5))
        heat[d] = hh

    feats = {}
    for name in ("theme_heat", "theme_heat_chg", "rank_in_theme", "ma_align", "slope5", "slope20", "vr5"):
        feats[name] = {}
    for d, hh in heat.items():
        i = di.get(d)
        if i is None:
            continue
        prev_d = days[i-5] if i >= 5 else None
        hh_prev = heat.get(prev_d, {}) if prev_d else {}
        row_heat, row_chg, row_rank, row_align, row_s5, row_s20, row_vr = {}, {}, {}, {}, {}, {}, {}
        theme_members = defaultdict(list)
        for c in codes:
            j = ci[c]
            if not np.isfinite(C[i, j]):
                continue
            for t in code_themes.get(c, []):
                theme_members[t].append(c)
        for c in codes:
            themes = code_themes.get(c, [])
            if not themes:
                continue
            j = ci.get(c)
            if j is None:
                continue
            h = max((hh.get(t, 0) for t in themes), default=0)
            hp = max((hh_prev.get(t, 0) for t in themes), default=0)
            row_heat[c] = h
            row_chg[c] = h - hp
            best_rank = 1.0
            for t in themes:
                mem = theme_members[t]
                if len(mem) < 5:
                    continue
                vals = [(ci[m], ret5[i, ci[m]]) for m in mem if ci.get(m) is not None and np.isfinite(ret5[i, ci[m]])]
                if len(vals) < 5:
                    continue
                vals.sort(key=lambda x: x[1])
                pos = [k for k, (jj, _) in enumerate(vals) if jj == j]
                if pos:
                    best_rank = min(best_rank, pos[0]/max(len(vals)-1, 1))
            row_rank[c] = best_rank
            if np.isfinite(ma5[i, j]) and np.isfinite(ma20[i, j]) and np.isfinite(ma60[i, j]):
                row_align[c] = 1.0 if (C[i, j] > ma5[i, j] > ma20[i, j] > ma60[i, j]) else 0.0
            if np.isfinite(slope5[i, j]):
                row_s5[c] = slope5[i, j]
            if np.isfinite(slope20[i, j]):
                row_s20[c] = slope20[i, j]
            if np.isfinite(vr5[i, j]):
                row_vr[c] = vr5[i, j]
        feats["theme_heat"][d] = row_heat
        feats["theme_heat_chg"][d] = row_chg
        feats["rank_in_theme"][d] = row_rank
        feats["ma_align"][d] = row_align
        feats["slope5"][d] = row_s5
        feats["slope20"][d] = row_s20
        feats["vr5"][d] = row_vr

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
        dd = np.sqrt((rx**2).sum()*(ry**2).sum())
        return float((rx*ry).sum()/dd) if dd > 0 else np.nan

    res = {}
    for name, table in feats.items():
        for h in (1, 3, 5):
            ics, by = [], {}
            for d, row in table.items():
                i = di.get(d)
                if i is None or i + 1 + h >= len(days):
                    continue
                ed, xd = days[i+1], days[i+1+h]
                xs, ys = [], []
                for c, v in row.items():
                    j = ci.get(c)
                    if j is None or not np.isfinite(v):
                        continue
                    q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                    if not q0 or not q1:
                        continue
                    try:
                        r = float(q1["open"])/float(q0["open"]) - 1
                    except (KeyError, TypeError, ValueError):
                        continue
                    if np.isfinite(r):
                        xs.append(v); ys.append(r)
                if len(xs) < 200:
                    continue
                ic = spearman(np.array(xs), np.array(ys))
                if ic == ic:
                    ics.append(ic); by.setdefault(d[:4], []).append(ic)
            if len(ics) < 50:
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

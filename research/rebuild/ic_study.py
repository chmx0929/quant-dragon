#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""IC 研究（重建第一块）：2024-2026 全市场，候选因子对 T+1→T+1+h 开盘收益的
日度截面 Rank IC，分年统计 t 值。目的是先找到统计显著的信号，再谈策略。

输出：research/rebuild/ic_study.json
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/ic_study.json"
HORIZONS = (1, 5, 10, 20)
START = "20240101"


def rankdata(a):
    """平均秩（处理并列），返回 float 数组。"""
    n = len(a)
    order = np.argsort(a)
    ranks = np.empty(n, dtype=float)
    ranks[order] = np.arange(1, n + 1, dtype=float)
    # 并列取平均
    s = a[order]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and s[j + 1] == s[i]:
            j += 1
        if j > i:
            avg = (i + j + 2) / 2.0
            ranks[order[i:j+1]] = avg
        i = j + 1
    return ranks


def spearman(x, y):
    rx, ry = rankdata(x), rankdata(y)
    rx = rx - rx.mean(); ry = ry - ry.mean()
    d = np.sqrt((rx**2).sum() * (ry**2).sum())
    return float((rx*ry).sum()/d) if d > 0 else np.nan


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan, dtype=np.float32)
    C = np.full((n_d, n_c), np.nan, dtype=np.float32)
    H = np.full((n_d, n_c), np.nan, dtype=np.float32)
    L = np.full((n_d, n_c), np.nan, dtype=np.float32)
    A = np.full((n_d, n_c), np.nan, dtype=np.float32)
    T = np.full((n_d, n_c), np.nan, dtype=np.float32)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan)
            C[i, j] = float(q.get("close") or np.nan)
            H[i, j] = float(q.get("high") or np.nan)
            L[i, j] = float(q.get("low") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            T[i, j] = float(q.get("turnover_rate") or np.nan)
    print(f"[matrix] {n_d}x{n_c}")

    def roll_mean(x, w):
        out = np.full_like(x, np.nan)
        cs = np.nancumsum(np.where(np.isnan(x), 0, x), axis=0)
        cnt = np.cumsum(~np.isnan(x), axis=0)
        for i in range(w - 1, n_d):
            s = cs[i] - (cs[i - w] if i >= w else 0)
            c2 = cnt[i] - (cnt[i - w] if i >= w else 0)
            with np.errstate(invalid="ignore", divide="ignore"):
                out[i] = np.where(c2 == w, s / w, np.nan)
        return out

    ma20 = roll_mean(C, 20); ma60 = roll_mean(C, 60)
    amt20 = roll_mean(A, 20)
    factors = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        factors["ret5"] = C / np.roll(C, 5, axis=0) - 1
        factors["ret20"] = C / np.roll(C, 20, axis=0) - 1
        factors["ret60"] = C / np.roll(C, 60, axis=0) - 1
        factors["rev5"] = -factors["ret5"]
        factors["dist_ma20"] = C / ma20 - 1
        factors["dist_ma60"] = C / ma60 - 1
        factors["vr5"] = A / roll_mean(A, 5)
        factors["turnover"] = T
        factors["lnamt"] = np.log1p(A / 1e8)
        hi20 = np.full_like(C, np.nan)
        lo20 = np.full_like(C, np.nan)
        for i in range(20, n_d):
            hi20[i] = np.nanmax(H[i - 20:i], axis=0)
            lo20[i] = np.nanmin(L[i - 20:i], axis=0)
        factors["high20_prox"] = C / hi20 - 1
        factors["low20_dist"] = C / lo20 - 1
        rets1 = C / np.roll(C, 1, axis=0) - 1
        vol20 = np.full_like(C, np.nan)
        for i in range(20, n_d):
            vol20[i] = np.nanstd(rets1[i - 20:i], axis=0)
        factors["vol20"] = vol20

    res = {}
    for h in HORIZONS:
        fwd = np.full_like(C, np.nan)
        fwd[:-1-h] = O[1+h:] / O[1:-h] - 1
        for name, f in factors.items():
            ics, by_year = [], {}
            for i in range(60, n_d - h - 1):
                d = days[i]
                if d < START:
                    continue
                x = f[i].astype(float)
                y = fwd[i].astype(float)
                m = np.isfinite(x) & np.isfinite(y) & (A[i] > 5e7) & (C[i] > 2)
                if m.sum() < 200:
                    continue
                ic = spearman(x[m], y[m])
                if ic == ic:
                    ics.append(ic)
                    by_year.setdefault(d[:4], []).append(ic)
            if len(ics) < 100:
                continue
            a = np.array(ics)
            sd = a.std(ddof=1)
            res.setdefault(name, {})[f"h{h}"] = {
                "n_days": len(a), "ic_mean": round(float(a.mean()), 4),
                "ic_sd": round(float(sd), 4),
                "t": round(float(a.mean()/(sd/np.sqrt(len(a)))), 2),
                "pos_ratio": round(float((a > 0).mean()*100), 1),
                "by_year": {y: round(float(np.mean(v)), 4) for y, v in sorted(by_year.items())},
            }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    # 打印按 |t| 排序
    rows = []
    for f, v in res.items():
        for hh, s in v.items():
            rows.append((abs(s["t"]), f, hh, s))
    rows.sort(reverse=True)
    print(f"{'factor':16s}{'hor':>5s}{'IC':>9s}{'t':>7s}{'pos%':>7s}  by_year")
    for _, f, hh, s in rows[:20]:
        print(f"{f:16s}{hh:>5s}{s['ic_mean']:9.4f}{s['t']:7.2f}{s['pos_ratio']:7.1f}  {s['by_year']}")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

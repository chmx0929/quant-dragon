#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ML 版：全特征 LightGBM 预测 T+1→T+5 开盘超额，每日取 Top1（1 只/天、3 仓、持 4 天）。

训练：逐年 walk-forward（2023 用 <=2022，2024 用 <=2023，…），特征含价量与另类数据。
输出：research/rebuild/ml_top1.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRegressor

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/rebuild/ml_top1.json"
COST = 0.0026
SLOTS = 3
HOLD = 4
FEATS = ["ret5", "ret20", "ret60", "turnover", "vol20", "lnamt", "dist20", "high20", "gap",
         "winner", "margin5", "lg"]


def load(pre):
    best = None
    for p in (ROOT / "data" / "alt").glob(pre + "_*.pkl"):
        m = re.fullmatch(pre + r"_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    days = sorted(mkt)
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    O = np.full((n_d, n_c), np.nan); C = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); T = np.full((n_d, n_c), np.nan)
    P = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            O[i, j] = float(q.get("open") or np.nan); C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            T[i, j] = float(q.get("turnover_rate") or np.nan)
            P[i, j] = float(q.get("pct_chg") or np.nan)
    ret1 = np.full_like(C, np.nan); ret1[1:] = C[1:]/C[:-1] - 1
    vol20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        vol20[i] = np.nanstd(ret1[i-20:i], axis=0)
    ret5 = np.full_like(C, np.nan); ret20 = np.full_like(C, np.nan); ret60 = np.full_like(C, np.nan)
    ret5[5:] = C[5:]/C[:-5] - 1; ret20[20:] = C[20:]/C[:-20] - 1; ret60[60:] = C[60:]/C[:-60] - 1
    ma20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        ma20[i] = np.nanmean(C[i-20:i], axis=0)
    dist20 = C/ma20 - 1
    hi20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        hi20[i] = np.nanmax(C[i-20:i], axis=0)
    high20 = C/hi20 - 1
    gap = O/np.roll(C, 1, axis=0) - 1
    cyq = load("cyq"); flow = load("flow"); margin = load("margin")
    winner = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, v in (cyq.get(d) or {}).items():
            j = ci.get(c)
            if j is not None:
                try: winner[i, j] = float(v["winner_rate"])
                except (KeyError, TypeError, ValueError): pass
    lg = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, v in (flow.get(d) or {}).items():
            j = ci.get(c)
            if j is not None:
                try: lg[i, j] = float(v["lg"])
                except (KeyError, TypeError, ValueError): pass
    margin5 = np.full((n_d, n_c), np.nan)
    mdays = sorted(margin)
    mpos = {d: k for k, d in enumerate(mdays)}
    for i, d in enumerate(days):
        k = mpos.get(d)
        if k is None or k < 5:
            continue
        prev = margin[mdays[k-5]]; cur = margin[d]
        for c, v in cur.items():
            j = ci.get(c)
            p0 = (prev.get(c) or {}).get("rzye")
            if j is not None and p0 and v.get("rzye"):
                margin5[i, j] = float(v["rzye"])/float(p0) - 1

    mats = {"ret5": ret5, "ret20": ret20, "ret60": ret60, "turnover": T, "vol20": vol20,
            "lnamt": np.log1p(A/1e8), "dist20": dist20, "high20": high20, "gap": gap,
            "winner": winner, "margin5": margin5, "lg": lg}
    fwd = np.full_like(C, np.nan)
    fwd[:-1-HOLD] = O[1+HOLD:]/O[1:-HOLD] - 1
    rows = []
    for i in range(70, n_d - HOLD - 1):
        ok = np.isfinite(C[i]) & np.isfinite(ret20[i]) & np.isfinite(T[i]) & np.isfinite(A[i])
        ok &= (A[i] > 5e7) & (C[i] > 2) & np.isfinite(fwd[i]) & np.isfinite(O[i+1])
        idx = np.where(ok)[0]
        if len(idx) < 200:
            continue
        X = np.column_stack([mats[f][i][idx] for f in FEATS])
        y = fwd[i][idx]
        rows.append((i, idx, X, y))
    print(f"[rows] {len(rows)} 天")

    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idxd = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idxd.iterrows()}

    trades = []; active = []
    model = None; trained_year = None
    for (i, idx, X, y) in rows:
        d = days[i]
        yr = int(d[:4])
        if model is None or trained_year is None or yr > trained_year:
            tr = [(Xk, yk) for (ik, idk, Xk, yk) in rows if int(days[ik][:4]) < yr]
            if len(tr) < 30:
                continue
            Xtr = np.vstack([t[0] for t in tr]); ytr = np.concatenate([t[1] for t in tr])
            model = LGBMRegressor(n_estimators=300, learning_rate=0.03, num_leaves=31,
                                  min_child_samples=100, subsample=0.8, colsample_bytree=0.8,
                                  random_state=7, n_jobs=2, verbosity=-1)
            model.fit(np.nan_to_num(Xtr, nan=0.0), ytr)
            trained_year = yr
        active = [t for t in active if t["exit_i"] > i]
        if len(active) >= SLOTS:
            continue
        sc = model.predict(np.nan_to_num(X, nan=0.0))
        k = int(np.argmax(sc))
        j = int(idx[k])
        if not np.isfinite(O[i+1, j]) or O[i+1, j] >= C[i, j] * 1.095:
            continue
        e = O[i+1, j]; x = O[i+1+HOLD, j]
        if not (np.isfinite(e) and np.isfinite(x)) or e <= 0:
            continue
        ed, xd = days[i+1], days[i+1+HOLD]
        ir = iopen[xd]/iopen[ed] - 1 if xd in iopen and ed in iopen else np.nan
        net = x/e - 1 - COST
        trades.append({"date": d, "code": codes[j], "net": net, "ex": net - ir})
        active.append({"code": codes[j], "exit_i": i + 1 + HOLD})
    if not trades:
        print("no trades"); return 2
    by = {}
    for t in trades:
        by.setdefault(t["date"][:4], []).append(t)
    yearly = {}
    for y, ts in sorted(by.items()):
        eq = 1.0
        for t in ts:
            eq *= (1 + t["net"]/SLOTS)
        yearly[y] = {"n": len(ts), "cum": round((eq-1)*100, 2),
                     "ex": round(float(np.mean([t["ex"] for t in ts]))*100, 3),
                     "win": round(float(np.mean([t["ex"] > 0 for t in ts])*100), 1)}
    allv = np.array([t["ex"] for t in trades if np.isfinite(t["ex"])])
    res = {"n": len(trades), "ex_mean": round(float(allv.mean())*100, 3),
           "t": round(float(allv.mean()/(allv.std(ddof=1)/np.sqrt(len(allv)))), 2),
           "by_year": yearly}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

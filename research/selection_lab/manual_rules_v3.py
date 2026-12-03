#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人工经验规则回测 v2：三个变体（2026-11-30 用户口径）。

  公共条件：总市值 >= 100 亿；日线 close>MA5>MA10>MA20 且 MA20 上行；
            周线 close>MA25 且 MA25 上行；成交额 > 2 亿；涨幅 0.5%~9.5%
  A 放量突破：成交额 > 1.15×前5日均额 且 close > 前20日最高（突破）
  B 多头放量：同上但不要求新高
  C 缩量回踩后放量：昨日下跌且缩量（<0.8×前5日均额），今日放量 >1.3×前5日均额
执行：T+1 开盘买，持 1/2/3 日开盘卖，每日 1 只，1 仓，无止损，含成本
输出：research/selection_lab/manual_rules_v3.json
"""
from __future__ import annotations

import json
import pickle
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/manual_rules_v2.json"
COST = 0.0026


def load_basic():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    basic = load_basic()
    days = sorted(mkt)
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    C = np.full((n_d, n_c), np.nan); H = np.full((n_d, n_c), np.nan)
    A = np.full((n_d, n_c), np.nan); P = np.full((n_d, n_c), np.nan)
    MV = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        bd = basic.get(d) or {}
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            C[i, j] = float(q.get("close") or np.nan)
            H[i, j] = float(q.get("high") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            P[i, j] = float(q.get("pct_chg") or np.nan)
            b = bd.get(c) or {}
            MV[i, j] = float(b.get("total_mv") or np.nan) * 1e4 if b.get("total_mv") else np.nan
    print(f"[matrix] {n_d}x{n_c}")

    def roll(x, w, fn=np.nanmean):
        out = np.full_like(x, np.nan)
        for i in range(w, len(x)):
            out[i] = fn(x[i-w:i], axis=0)   # 不含当日
        return out

    ma5, ma10, ma20, ma25 = np.full_like(C, np.nan), np.full_like(C, np.nan), np.full_like(C, np.nan), np.full_like(C, np.nan)
    for i in range(5, n_d):
        ma5[i] = np.nanmean(C[i-4:i+1], axis=0)
    for i in range(10, n_d):
        ma10[i] = np.nanmean(C[i-9:i+1], axis=0)
    for i in range(20, n_d):
        ma20[i] = np.nanmean(C[i-19:i+1], axis=0)
    for i in range(25, n_d):
        ma25[i] = np.nanmean(C[i-24:i+1], axis=0)
    amt5 = roll(A, 5)
    hi20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        hi20[i] = np.nanmax(H[i-20:i], axis=0)
    ma20_slope = np.full_like(C, np.nan); ma25_slope = np.full_like(C, np.nan)
    for i in range(25, n_d):
        ma20_slope[i] = ma20[i]/ma20[i-5] - 1
        ma25_slope[i] = ma25[i]/ma25[i-5] - 1
    up_amt = np.where(P > 0, A, np.nan); dn_amt = np.where(P < 0, A, np.nan)
    up_m = roll(up_amt, 10); dn_m = roll(dn_amt, 10)
    ratio_10 = up_m/np.maximum(dn_m, 1.0)

    base_ok = ((MV >= 1e10) & (C > ma5) & (ma5 > ma10) & (ma10 > ma20) &
               (ma20_slope > 0) & (C > ma25) & (ma25_slope > 0) &
               (P > 0.5) & (P < 9.5) & (A > 2e8) & (ratio_10 > 1.1))
    conds = {
        "A_放量突破20日新高": base_ok & (A > 1.15*amt5) & (C > hi20),
        "C_缩量回踩后放量": base_ok & (A > 1.3*amt5) & (np.roll(P, 1, axis=0) < 0) &
                            (np.roll(A, 1, axis=0) < 0.8*np.roll(amt5, 1, axis=0)),
        "D_上穿5日线": (MV >= 1e10) & (C > ma20) & (ma20_slope > 0) & (C > ma5) &
                      (np.roll(C, 1, axis=0) <= np.roll(ma5, 1, axis=0)) &
                      (P > 1.0) & (P < 9.5) & (A > 1.2*amt5) & (A > 2e8),
        "E_上穿5日线+周线多头": (MV >= 1e10) & (C > ma20) & (ma20_slope > 0) & (C > ma5) & (C > ma25) & (ma25_slope > 0) &
                      (np.roll(C, 1, axis=0) <= np.roll(ma5, 1, axis=0)) &
                      (P > 1.0) & (P < 9.5) & (A > 1.2*amt5) & (A > 2e8),
    }
    for k, v in conds.items():
        print(f"[cond] {k}: {int(v.sum())}")

    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    out = {}
    for vname, cond in conds.items():
        picks = []
        for i in range(30, n_d-3):
            js = np.where(cond[i])[0]
            if len(js) == 0:
                continue
            def key(j):
                r = A[i, j]/amt5[i, j] if amt5[i, j] == amt5[i, j] and amt5[i, j] > 0 else 0
                br = C[i, j]/hi20[i, j] - 1 if hi20[i, j] == hi20[i, j] and hi20[i, j] > 0 else 0
                return r*(1+br*10)
            picks.append((days[i], codes[max(js, key=key)]))
        res = {}
        for h in (1, 3, 5, 10):
            exs = []
            for d, code in picks:
                i = days.index(d)
                if i+1+h >= n_d:
                    continue
                ed, xd = days[i+1], days[i+1+h]
                q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
                if not q0 or not q1:
                    continue
                try:
                    r = float(q1["open"])/float(q0["open"]) - 1 - COST
                    ir = iopen[xd]/iopen[ed] - 1
                except (KeyError, TypeError, ValueError, ZeroDivisionError):
                    continue
                exs.append(r-ir)
            if exs:
                ex = np.array(exs)
                res[f"hold{h}"] = {"n": len(ex), "ex_win": round(float((ex > 0).mean()*100), 1),
                                   "ex_mean": round(float(ex.mean()*100), 3),
                                   "cum": round(float((1+ex/3).prod()-1)*100, 2)}
        out[vname] = res
        print(vname, json.dumps(res, ensure_ascii=False))

    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": out}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

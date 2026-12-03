#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""人工经验规则回测（2026-11-30，用户口径）：

  1) 不做百亿以下：总市值 >= 100 亿
  2) 缩量下跌、放量上涨（放量上涨：涨幅>0.5% 且 成交额 > 1.15×5日均额；
     10 日「上涨日均额 / 下跌日均额」> 1.1）
  3) 多周期突破：日线 close > MA5 > MA10 > MA20 且 MA20 上行；
     周线 close > MA25 且 MA25 上行；20 日新高突破
  4) 不看舆情
执行：T+1 开盘买，持有 1/2/3 日开盘卖，每日最多 1 只，1 仓，无止损，含成本
输出：research/selection_lab/manual_rules.json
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
OUT = ROOT / "research/selection_lab/manual_rules.json"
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
    print(f"[data] basic days={len(basic)}")
    days = sorted(mkt)
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    C = np.full((n_d, n_c), np.nan); H = np.full((n_d, n_c), np.nan)
    O = np.full((n_d, n_c), np.nan); A = np.full((n_d, n_c), np.nan)
    P = np.full((n_d, n_c), np.nan); MV = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        bd = basic.get(d) or {}
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            C[i, j] = float(q.get("close") or np.nan); H[i, j] = float(q.get("high") or np.nan)
            O[i, j] = float(q.get("open") or np.nan); A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            P[i, j] = float(q.get("pct_chg") or np.nan)
            b = bd.get(c) or {}
            MV[i, j] = float(b.get("total_mv") or np.nan) * 1e4 if b.get("total_mv") else np.nan
    print(f"[matrix] {n_d}x{n_c}")

    def roll(x, w, fn=np.nanmean):
        out = np.full_like(x, np.nan)
        for i in range(w-1, len(x)):
            out[i] = fn(x[i-w+1:i+1], axis=0)
        return out

    ma5, ma10, ma20, ma25 = roll(C, 5), roll(C, 10), roll(C, 20), roll(C, 25)
    amt5 = roll(A, 5)
    hi20 = np.full_like(C, np.nan)
    for i in range(20, n_d):
        hi20[i] = np.nanmax(H[i-20:i], axis=0)
    ma20_slope = ma20/np.roll(ma20, 5, axis=0) - 1
    ma25_slope = ma25/np.roll(ma25, 5, axis=0) - 1
    # 10 日「上涨日均额 / 下跌日均额」
    up_amt = np.where(P > 0, A, np.nan)
    dn_amt = np.where(P < 0, A, np.nan)
    up_m = roll(up_amt, 10, np.nanmean); dn_m = roll(dn_amt, 10, np.nanmean)
    ratio_10 = up_m/np.maximum(dn_m, 1.0)

    cond = ((MV >= 1e10) &                        # 总市值 >= 100 亿（元）
            (C > ma5) & (ma5 > ma10) & (ma10 > ma20) & (ma20_slope > 0) &
            (C > ma25) & (ma25_slope > 0) &
            (C > hi20) &
            (P > 0.5) & (P < 9.5) &
            (A > 1.15*amt5) & (A > 2e8) &
            (ratio_10 > 1.1))
    print(f"[cond] candidate-days={int(cond.sum())}")

    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    trades = []
    by_day = {}
    for i in range(30, n_d-3):
        js = np.where(cond[i])[0]
        if len(js) == 0:
            continue
        d = days[i]
        # 排序键：放量强度 × 突破幅度
        def key(j):
            r = A[i, j]/max(amt5[i, j], 1.0) if amt5[i, j] == amt5[i, j] else 0
            br = C[i, j]/hi20[i, j] - 1 if hi20[i, j] == hi20[i, j] else 0
            return r*(1+br*10)
        jb = max(js, key=key)
        code = codes[jb]
        for h in (1, 2, 3):
            if i+1+h >= n_d:
                continue
            ed, xd = days[i+1], days[i+1+h]
            q0 = (mkt.get(ed) or {}).get(code); q1 = (mkt.get(xd) or {}).get(code)
            if not q0 or not q1:
                continue
            try:
                entry = float(q0["open"]); exitp = float(q1["open"])
                ir = iopen[xd]/iopen[ed] - 1
                r = exitp/entry - 1 - COST
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            trades.append({"day": d, "code": code, "h": h, "ret": r, "ex": r - ir})

    res = {}
    for h in (1, 2, 3):
        sub = [t for t in trades if t["h"] == h]
        if not sub:
            continue
        ex = np.array([t["ex"] for t in sub])
        res[f"hold{h}"] = {"n": len(sub),
                           "ex_win": round(float((ex > 0).mean()*100), 1),
                           "ex_mean": round(float(ex.mean()*100), 3),
                           "cum": round(float((1+ex/3).prod()-1)*100, 2)}
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "rule": "mv>=100e8 & MA5>MA10>MA20 & close>MA25(周线) & 20日新高 & 放量上涨 & 10日涨跌量比>1.1",
                               "result": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

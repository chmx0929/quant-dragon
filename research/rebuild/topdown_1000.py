#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""10:00 盘中信号：用开盘 30 分钟量能预估全天量，判断「放量突破 MA7」是否成立。

流程（每个交易日 10:00）：
  1. 大盘：上证 MA7/28/56 → 牛熊
  2. 板块：行业 ETF 站上 MA7 + 概念多头排列
  3. 个股：10:00 价 > 昨日 MA7、涨幅 > 2.5%、预估全天量 > 1.2×5日均量
  4. 10:00 价买入；出场：收盘跌破 MA7 或跌 5% → 次日开盘卖；最长持 5 日
数据：agg5_mainboard（2024-2026，3058 只）
输出：research/rebuild/topdown_1000.json
"""
from __future__ import annotations
import json, pickle, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = sorted((ROOT / "data" / "backtest" / "cache").glob("marketx_20220104_*.pkl"))[-1]
AGG = ROOT / "data" / "mins" / "agg5_mainboard_20240102_20261127.pkl"
IND = ROOT / "research" / "selection_lab" / "industry_map.pkl"
ETF = ROOT / "data" / "etf" / "industry_etf.pkl"
CONC = ROOT / "data" / "ths" / "concept_daily.pkl"
THSM = ROOT / "data" / "backtest" / "cache" / "ths_narrow_739.pkl"
OUT = ROOT / "research" / "rebuild" / "topdown_1000.json"
VOL_SHARE = 0.303        # 10:00 前占全天比例（实测中位）
COST = 0.0026


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    agg = pickle.loads(AGG.read_bytes())
    ind = pickle.loads(IND.read_bytes())
    etf = pickle.loads(ETF.read_bytes())
    conc = pickle.loads(CONC.read_bytes())
    thsm = pickle.loads(THSM.read_bytes())
    days = sorted(d for d in agg if d != "_done")
    codes = sorted({c for d in days for c in agg[d]})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    C = np.full((n_d, n_c), np.nan); A = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        for c, q in (mkt.get(d) or {}).items():
            j = ci.get(c)
            if j is None:
                continue
            C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
    ma7 = np.full((n_d, n_c), np.nan); ma28 = np.full((n_d, n_c), np.nan)
    for i in range(7, n_d):
        ma7[i] = np.nanmean(C[i-7:i], axis=0)
    for i in range(28, n_d):
        ma28[i] = np.nanmean(C[i-28:i], axis=0)
    vma5 = np.full((n_d, n_c), np.nan)
    for i in range(5, n_d):
        vma5[i] = np.nanmean(A[i-5:i], axis=0)
    # 大盘
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idf = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    imap = {str(r["trade_date"]): float(r["close"]) for _, r in idf.iterrows()}
    icl = np.array([imap.get(d, np.nan) for d in days])
    ima7 = np.full(n_d, np.nan); ima28 = np.full(n_d, np.nan); ima56 = np.full(n_d, np.nan)
    for i in range(7, n_d):
        ima7[i] = np.nanmean(icl[i-7:i])
    for i in range(28, n_d):
        ima28[i] = np.nanmean(icl[i-28:i])
    for i in range(56, n_d):
        ima56[i] = np.nanmean(icl[i-56:i])
    mkt_bull = np.isfinite(ima7) & np.isfinite(ima28) & np.isfinite(ima56) & (ima7 > ima28) & (ima28 > ima56)
    # 板块 ETF 站上 MA7
    day_i = {d: i for i, d in enumerate(days)}
    sec_ok = defaultdict(lambda: np.zeros(n_d, dtype=bool))
    for s, e in etf.items():
        cl = np.full(n_d, np.nan)
        m2 = {d: i for i, d in enumerate(e["dates"])}
        for i, d in enumerate(days):
            j = m2.get(d)
            if j is not None:
                cl[i] = e["close"][j]
        m7 = np.full(n_d, np.nan)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            if np.isfinite(seg).all():
                m7[i] = seg.mean()
        sec_ok[s] = np.isfinite(cl) & np.isfinite(m7) & (cl > m7)
    # 概念多头排列
    conc_bull = {}
    for nm, v in conc.items():
        cl = np.full(n_d, np.nan)
        m2 = {d: i for i, d in enumerate(v["dates"])}
        for i, d in enumerate(days):
            j = m2.get(d)
            if j is not None:
                cl[i] = v["close"][j]
        m7 = np.full(n_d, np.nan); m28 = np.full(n_d, np.nan); m56 = np.full(n_d, np.nan)
        for i in range(7, n_d):
            seg = cl[i-7:i]
            if np.isfinite(seg).all(): m7[i] = seg.mean()
        for i in range(28, n_d):
            seg = cl[i-28:i]
            if np.isfinite(seg).all(): m28[i] = seg.mean()
        for i in range(56, n_d):
            seg = cl[i-56:i]
            if np.isfinite(seg).all(): m56[i] = seg.mean()
        conc_bull[nm] = np.isfinite(m7) & np.isfinite(m28) & np.isfinite(m56) & (m7 > m28) & (m28 > m56)
    code_conc = {}
    for nm, cs in thsm.items():
        if nm not in conc_bull:
            continue
        for c in cs:
            code_conc.setdefault(c, []).append(nm)

    trades = []
    for i in range(60, n_d - 6):
        d = days[i]
        if not (mkt_bull[i] if True else False):
            continue
        for c, v in (agg.get(d) or {}).items():
            j = ci.get(c)
            if j is None or v["v10"] <= 0 or v["o"] <= 0:
                continue
            s = ind.get(c)
            if not s or not sec_ok[s][i]:
                continue
            cls = code_conc.get(c, [])
            if not any(conc_bull[nm][i] for nm in cls):
                continue
            proj_vol = v["v10"] / VOL_SHARE
            if not (np.isfinite(vma5[i-1, j]) and proj_vol > 1.2*vma5[i-1, j]):
                continue
            if not (np.isfinite(ma7[i-1, j]) and v["c10"] > ma7[i-1, j]):
                continue
            prev_close = float(((mkt.get(days[i-1]) or {}).get(c) or {}).get("close") or 0)
            if prev_close <= 0 or v["c10"]/prev_close - 1 <= 0.025:
                continue
            if not (np.isfinite(ma28[i-1, j]) and v["c10"] > ma28[i-1, j]):
                continue
            trades.append({"date": d, "code": c, "entry": v["c10"]})
    # 按天最多 2 只，简单取前 2
    byday = defaultdict(list)
    for t in trades:
        byday[t["date"]].append(t)
    picked = []
    for d, lst in byday.items():
        picked.extend(lst[:2])
    # 出场：次日开盘（T+1）或 5 日；简化：持 3 日开盘卖
    res = []
    for t in picked:
        i = day_i[t["date"]]; j = ci[t["code"]]
        if i + 4 >= n_d:
            continue
        xd = days[i+3]
        q = (mkt.get(xd) or {}).get(t["code"])
        if not q:
            continue
        x = float(q["open"])
        if x <= 0:
            continue
        res.append(x/t["entry"] - 1 - COST)
    arr = np.array(res) if res else np.array([])
    out = {"n": len(arr), "win": round(float((arr > 0).mean())*100, 1) if len(arr) else None,
           "mean": round(float(arr.mean())*100, 3) if len(arr) else None,
           "n_days": len(byday)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

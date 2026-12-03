#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块轮动 + 个股（2026-11-30，用户口径）：

  · 只做总市值 >= 100 亿
  · 先看板块再看个股：板块「5 日相对强度转强 + 成交额占比抬升」= 资金涌入
  · 跷跷板：防守板块（银行/煤炭/电力/石油/红利）5 日收益为负时，信号更强
  · 指标滞后于盘面 ⇒ 只用价格、成交量、均线，不用舆情
  · 买入：板块内 close>MA5>MA10 且 放量上涨 的最强一只
执行：T+1 开盘买，持 1/3 日开盘卖，每日 1 只，1 仓，无止损，含成本
输出：research/selection_lab/sector_rotation.json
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
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "research/selection_lab/sector_rotation.json"
COST = 0.0026
DEFENSIVE = ("银行", "煤炭", "电力", "石油", "燃气", "高速公路", "保险")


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
    ind = pickle.loads(IND.read_bytes())
    days = sorted(mkt)
    codes = sorted({c for d in days for c in (mkt.get(d) or {})})
    ci = {c: i for i, c in enumerate(codes)}
    n_d, n_c = len(days), len(codes)
    C = np.full((n_d, n_c), np.nan); A = np.full((n_d, n_c), np.nan)
    P = np.full((n_d, n_c), np.nan); MV = np.full((n_d, n_c), np.nan)
    for i, d in enumerate(days):
        bd = basic.get(d) or {}
        for c, q in (mkt.get(d) or {}).items():
            j = ci[c]
            C[i, j] = float(q.get("close") or np.nan)
            A[i, j] = float(q.get("amount") or np.nan) * 1000.0
            P[i, j] = float(q.get("pct_chg") or np.nan)
            b = bd.get(c) or {}
            MV[i, j] = float(b.get("total_mv") or np.nan) * 1e4 if b.get("total_mv") else np.nan
    print(f"[matrix] {n_d}x{n_c}")

    sectors = {}
    for c, j in ci.items():
        s = ind.get(c, "NA")
        sectors.setdefault(s, []).append(j)
    sectors = {k: np.array(v) for k, v in sectors.items() if len(v) >= 5}
    print(f"[sectors] {len(sectors)}")

    def roll(x, w, fn=np.nanmean):
        out = np.full_like(x, np.nan)
        for i in range(w, len(x)):
            out[i] = fn(x[i-w:i], axis=0)
        return out

    ma5 = np.full_like(C, np.nan); ma10 = np.full_like(C, np.nan)
    for i in range(5, n_d):
        ma5[i] = np.nanmean(C[i-4:i+1], axis=0)
    for i in range(10, n_d):
        ma10[i] = np.nanmean(C[i-9:i+1], axis=0)
    amt5 = roll(A, 5)

    big = MV >= 1e10
    sec_ret = {s: np.full(n_d, np.nan) for s in sectors}
    sec_amt = {s: np.full(n_d, np.nan) for s in sectors}
    tot_amt = np.nansum(A, axis=1)
    for s, cols in sectors.items():
        for i in range(n_d):
            m = big[i, cols] & ~np.isnan(P[i, cols])
            if m.sum() < 3:
                continue
            sec_ret[s][i] = float(np.nanmean(P[i, cols][m]))/100.0
            sec_amt[s][i] = float(np.nansum(A[i, cols]))/max(tot_amt[i], 1.0)
    print("[sector] stats done")

    def sec_ret_n(s, i, n):
        if i-n < 0:
            return np.nan
        v = sec_ret[s][i-n:i]
        return float(np.nansum(v)) if not np.isnan(v).all() else np.nan

    def pick_for_day(i, use_seesaw=True, rank="amt"):
        cands = []
        for s, cols in sectors.items():
            r5 = sec_ret_n(s, i, 5); r20 = sec_ret_n(s, i, 20)
            if not (r5 == r5 and r20 == r20):
                continue
            if not (r5 > 0 and r5 > r20/4):      # 5 日转强
                continue
            share = sec_amt[s][i]
            base = np.nanmean(sec_amt[s][i-6:i-1]) if i >= 6 else np.nan
            if not (share == share and base == base and share > 1.1*base):
                continue
            if use_seesaw:
                defs = [sec_ret_n(t, i, 5) for t in sectors if any(k in t for k in DEFENSIVE)]
                defs = [x for x in defs if x == x]
                if defs and float(np.mean(defs)) > 0:
                    continue                      # 防守板块没跌 ⇒ 没有跷跷板
            cands.append((s, r5))
        if not cands:
            return None
        # 选 5 日最强的板块
        s, _ = max(cands, key=lambda x: x[1])
        cols = sectors[s]
        ok = (big[i] & (C[i] > ma5[i]) & (ma5[i] > ma10[i]) & (P[i] > 0.5) & (P[i] < 9.5)
              & (A[i] > 1.15*amt5[i]) & (A[i] > 2e8))
        ok[:] = ok & np.isin(np.arange(n_c), cols)
        js = np.where(ok)[0]
        if len(js) == 0:
            return None
        if rank == "amt":
            j = max(js, key=lambda k: A[i, k]/max(amt5[i, k], 1.0) if amt5[i, k] == amt5[i, k] else 0)
        else:
            j = max(js, key=lambda k: P[i, k])
        return codes[j]

    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    out = {}
    for name, seesaw, rank in (("rot_seesaw_amt", True, "amt"), ("rot_amt", False, "amt"),
                               ("rot_seesaw_pct", True, "pct")):
        picks = []
        for i in range(35, n_d-4):
            c = pick_for_day(i, use_seesaw=seesaw, rank=rank)
            if c:
                picks.append((days[i], c, i))
        res = {}
        for h in (1, 3):
            exs = []
            for d, c, i in picks:
                if i+1+h >= n_d:
                    continue
                ed, xd = days[i+1], days[i+1+h]
                q0 = (mkt.get(ed) or {}).get(c); q1 = (mkt.get(xd) or {}).get(c)
                if not q0 or not q1:
                    continue
                try:
                    r = float(q1["open"])/float(q0["open"]) - 1 - COST
                    ir = iopen[xd]/iopen[ed] - 1
                except (KeyError, TypeError, ValueError):
                    continue
                exs.append(r-ir)
            if exs:
                ex = np.array(exs)
                res[f"hold{h}"] = {"n": len(ex), "ex_win": round(float((ex > 0).mean()*100), 1),
                                   "ex_mean": round(float(ex.mean()*100), 3),
                                   "cum": round(float((1+ex/3).prod()-1)*100, 2)}
        out[name] = {"signals": len(picks), **res}
        print(name, json.dumps(out[name], ensure_ascii=False))

    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": out}, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

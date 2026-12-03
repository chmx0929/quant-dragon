#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""概念指数轮动（2026）：只看同花顺概念指数的「当日排名跃升」，先板块后个股。

信号（T 日收盘）：
  · 概念当日涨幅 pct > 1%
  · 概念排名跃升：rank(T-1) - rank(T) >= 30（2500 个概念里前进 30 名）
  · 取满足条件里 pct 最高的 3 个概念
个股（T 日收盘）：
  · 属于上述概念；总市值 >= 100 亿；close>MA5>MA10；涨幅 0.5~9.5%
  · 成交额 > 1.15×前 5 日均额
  · 排序：成交额放大倍数
执行：T+1 开盘买，持 1/3 日开盘卖，每日 1 只，1 仓，无止损，含成本
输出：research/selection_lab/concept_rotation.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
THS = ROOT / "data/plugin/ths_daily_2026.pkl"
THEMES = ROOT / "data/theme_map/stock_themes_20261116.json"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/concept_rotation.json"
COST = 0.0026


def load_basic():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    df = pickle.loads(THS.read_bytes())
    df["date"] = df["date"].astype(str)
    piv = df.pivot_table(index="date", columns="ts_code", values="pct", aggfunc="first")
    rank = piv.rank(axis=1, ascending=False)
    rank_prev = rank.shift(1)
    jump = rank_prev - rank
    dates = list(piv.index)
    print(f"[ths] {len(dates)} days, {piv.shape[1]} concepts")

    themes = json.loads(THEMES.read_text(encoding="utf-8"))
    code2themes = {k: set(v) for k, v in themes.items()}
    # 概念名 → 成分股（用同花顺概念代码反查不到名字，这里用 stock→theme 名匹配）
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    basic = load_basic()
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}
    try:
        name_df = pro.ths_index(exchange="A", type="N", fields="ts_code,name")
        code2name = {str(r["ts_code"]): str(r["name"]) for _, r in name_df.iterrows()}
    except Exception:  # noqa: BLE001
        code2name = {}
    print(f"[ths] name map {len(code2name)}")

    def stock_ma(code, d):
        i = di.get(d)
        if i is None or i < 10:
            return None
        vals = []
        for k in range(i-9, i+1):
            q = (mkt.get(days[k]) or {}).get(code)
            if not q:
                return None
            vals.append(float(q["close"]))
        return np.mean(vals[-5:]), np.mean(vals[-10:]), vals[-1]

    def pick(d):
        if d not in piv.index:
            return None
        cday = piv.loc[d]
        jday = jump.loc[d]
        ok = [(c, v) for c, v in cday.items() if v == v and v > 1.0 and jday.get(c, 0) == jday.get(c, 0) and jday[c] >= 30]
        if not ok:
            return None
        ok.sort(key=lambda x: -x[1])
        best_stock = None
        for c, _ in ok[:3]:
            nm = code2name.get(c, "")
            if not nm:
                continue
            pool = [s for s, th in code2themes.items() if nm in th]
            cands = []
            q = mkt.get(d) or {}
            for s in pool:
                bar = q.get(s)
                if not bar:
                    continue
                b = (basic.get(d) or {}).get(s) or {}
                mv = float(b.get("total_mv") or 0) * 1e4
                if mv < 1e10:
                    continue
                pct = float(bar.get("pct_chg") or 0)
                if not (0.5 < pct < 9.5):
                    continue
                ma = stock_ma(s, d)
                if not ma:
                    continue
                ma5, ma10, close = ma
                if not (close > ma5 > ma10):
                    continue
                amts = [float(((mkt.get(days[k]) or {}).get(s) or {}).get("amount") or 0) for k in range(di[d]-5, di[d])]
                if not amts or float(bar.get("amount") or 0) <= 1.15*np.mean(amts):
                    continue
                cands.append((s, float(bar.get("amount") or 0)/max(np.mean(amts), 1e-9)))
            if cands:
                best_stock = max(cands, key=lambda x: x[1])[0]
                break
        return best_stock

    picks = []
    for d in dates:
        s = pick(d)
        if s:
            picks.append((d, s))
    print(f"[picks] {len(picks)}")
    res = {}
    for h in (1, 3):
        exs = []
        for d, s in picks:
            i = di.get(d)
            if i is None or i+1+h >= len(days):
                continue
            ed, xd = days[i+1], days[i+1+h]
            q0 = (mkt.get(ed) or {}).get(s); q1 = (mkt.get(xd) or {}).get(s)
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
    OUT.write_text(json.dumps({"generated_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
                               "results": res}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

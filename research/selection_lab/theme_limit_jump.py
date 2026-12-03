#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块信号 v2：题材内「涨停家数突变」（比价格排名更早）。

信号（T 日收盘）：
  · 题材内涨停家数（pct>=9.8）比前一日增加 >= 2，且当日 >= 2
  · 题材内 100 亿+ 成员的等权涨幅 > 0.5%
个股：属于该题材、总市值>=100亿、close>MA5、涨幅 0.5~9.5%、成交额>1.15×前5日均额
      按「首板上板时间不可能拿到」，这里按成交额放大倍数排序
执行：T+1 开盘买，持 1/3 日开盘卖，每日 1 只，1 仓，无止损，含成本
输出：research/selection_lab/theme_limit_jump.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
THEMES = ROOT / "data/theme_map/stock_themes_20261116.json"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/theme_limit_jump.json"
COST = 0.0026


def load_basic():
    best = None
    for p in (ROOT / "data" / "alt").glob("basic_*.pkl"):
        m = re.fullmatch(r"basic_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    return pickle.loads(best[1].read_bytes()) if best else {}


def main() -> int:
    themes = json.loads(THEMES.read_text(encoding="utf-8"))
    t2c = {}
    for c, ts in themes.items():
        for t in ts:
            t2c.setdefault(t, []).append(c)
    t2c = {k: v for k, v in t2c.items() if len(v) >= 5}
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    basic = load_basic()
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    # 每日每题材：涨停家数、100亿+成员等权涨幅
    lim = {t: np.zeros(len(days)) for t in t2c}
    for i, d in enumerate(days):
        q = mkt.get(d) or {}
        bd = basic.get(d) or {}
        for t, members in t2c.items():
            cnt = 0
            for c in members:
                bar = q.get(c)
                if not bar:
                    continue
                try:
                    pct = float(bar.get("pct_chg") or 0)
                except (TypeError, ValueError):
                    continue
                if pct >= 9.8:
                    cnt += 1
            lim[t][i] = cnt
    print("[signal] limit counts done")

    def pick(i):
        d = days[i]
        q = mkt.get(d) or {}
        bd = basic.get(d) or {}
        scored = []
        for t, members in t2c.items():
            if i < 1:
                continue
            inc = lim[t][i] - lim[t][i-1]
            if lim[t][i] < 2 or inc < 2:
                continue
            vals = []
            for c in members:
                bar = q.get(c)
                if not bar:
                    continue
                mv = float((bd.get(c) or {}).get("total_mv") or 0) * 1e4
                if mv < 1e10:
                    continue
                try:
                    vals.append(float(bar.get("pct_chg") or 0))
                except (TypeError, ValueError):
                    continue
            if vals and float(np.mean(vals)) > 0.5:
                scored.append((t, len(vals), inc))
        if not scored:
            return None
        scored.sort(key=lambda x: (-x[2], -x[1]))
        for t, _, _ in scored[:3]:
            cands = []
            for c in t2c[t]:
                bar = q.get(c)
                if not bar:
                    continue
                mv = float((bd.get(c) or {}).get("total_mv") or 0) * 1e4
                if mv < 1e10:
                    continue
                try:
                    pct = float(bar.get("pct_chg") or 0)
                except (TypeError, ValueError):
                    continue
                if not (0.5 < pct < 9.5):
                    continue
                closes = []
                okc = True
                for k in range(i-9, i+1):
                    qq = (mkt.get(days[k]) or {}).get(c)
                    if not qq:
                        okc = False
                        break
                    closes.append(float(qq["close"]))
                if not okc:
                    continue
                ma5 = np.mean(closes[-5:])
                if not (closes[-1] > ma5):
                    continue
                amts = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0) for k in range(i-5, i)]
                if not amts or float(bar.get("amount") or 0) <= 1.15*np.mean(amts):
                    continue
                cands.append((c, float(bar.get("amount") or 0)/max(np.mean(amts), 1e-9)))
            if cands:
                return max(cands, key=lambda x: x[1])[0]
        return None

    picks = []
    for i in range(30, len(days)-4):
        s = pick(i)
        if s:
            picks.append((i, s))
    print(f"[picks] {len(picks)}")
    res = {}
    for h in (1, 3):
        exs = []
        for i, s in picks:
            if i+1+h >= len(days):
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

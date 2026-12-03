#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材轮动（本地题材映射 + 等权指数）：先板块后个股。

板块指数 = 题材内成分股等权平均涨幅（只用总市值>=100亿的成员，保证与个股口径一致）
信号（T 日收盘）：
  · 题材当日涨幅 > 1%
  · 题材排名跃升：rank(T-1) - rank(T) >= 30
  · 取满足条件里涨幅最高的 3 个题材
个股：属于该题材、总市值>=100亿、close>MA5>MA10、涨幅 0.5~9.5%、
      成交额 > 1.15×前 5 日均额；按放量倍数取第一
执行：T+1 开盘买，持 1/3 日开盘卖，每日 1 只，1 仓，无止损，含成本
输出：research/selection_lab/theme_rotation.json
"""
from __future__ import annotations
import json, pickle, re, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
THEMES = ROOT / "data/theme_map/stock_themes_20261116.json"
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
OUT = ROOT / "research/selection_lab/theme_rotation.json"
COST = 0.0026
MIN_MEMBERS = 5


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
    t2c = {k: v for k, v in t2c.items() if len(v) >= MIN_MEMBERS}
    print(f"[themes] {len(t2c)}")
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    basic = load_basic()
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    # 题材日收益（等权，成员需 100 亿+）
    tpct = {}
    for t, members in t2c.items():
        arr = np.full(len(days), np.nan)
        for i, d in enumerate(days):
            bd = basic.get(d) or {}
            q = mkt.get(d) or {}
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
            if len(vals) >= 3:
                arr[i] = float(np.mean(vals))
        tpct[t] = arr
    print("[themes] index built")

    import pandas as pd
    mat = pd.DataFrame(tpct, index=days)
    rank = mat.rank(axis=1, ascending=False)
    jump = rank.shift(1) - rank

    def pick(i):
        d = days[i]
        row = mat.iloc[i]
        jrow = jump.iloc[i]
        ok = [(t, row[t]) for t in mat.columns
              if row[t] == row[t] and row[t] > 1.0 and jrow[t] == jrow[t] and jrow[t] >= 30]
        if not ok:
            return None
        ok.sort(key=lambda x: -x[1])
        for t, _ in ok[:3]:
            q = mkt.get(d) or {}
            bd = basic.get(d) or {}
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
                ma5, ma10, close = np.mean(closes[-5:]), np.mean(closes[-10:]), closes[-1]
                if not (close > ma5 > ma10):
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

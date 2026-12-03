#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中军池内部排序规则（事件级统计，2024-2026）：找出哪一类中军才赚钱。"""
from __future__ import annotations
import json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
KPL = ROOT / "data/backtest/cache/kpl_by_code_20240102_20261009.pkl"
OUT = ROOT / "research/rebuild/zhongjun_rules.json"


def main() -> int:
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    kpl = pickle.loads(KPL.read_bytes())
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    import scripts.backtest_plan_portfolio as B
    pro = B.TX._pro()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    iopen = {str(r["trade_date"]): float(r["open"]) for _, r in idx.iterrows()}

    events = []
    for d, rec in kpl.items():
        i = di.get(d)
        if i is None or i < 30:
            continue
        lrec = lim.get(d) or {}
        themes = defaultdict(list)
        for c, ts in rec.items():
            for t in ts:
                themes[t].append(c)
        # 每只票属于多少「热题材」（涨停数>=2）
        hot_count = defaultdict(int)
        for t, members in themes.items():
            if sum(1 for c in members if c in lrec) >= 2:
                for c in members:
                    hot_count[c] += 1
        for t, members in themes.items():
            heat = sum(1 for c in members if c in lrec)
            if heat < 2:
                continue
            cands = [(float(((mkt.get(d) or {}).get(c) or {}).get("amount") or 0), c) for c in members if c not in lrec]
            if not cands:
                continue
            cands.sort(reverse=True)
            for amt, c in cands[:3]:          # 前 3 只中军
                q = (mkt.get(d) or {}).get(c)
                if not q:
                    continue
                closes = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("close") or np.nan)
                          for k in range(i-25, i+1)]
                if len(closes) < 26 or not np.isfinite(closes).all():
                    continue
                c0 = closes[-1]
                amts = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("amount") or 0)
                        for k in range(max(0, i-10), i)]
                events.append({
                    "date": d, "code": c, "heat": heat, "hot_themes": hot_count[c],
                    "above5": c0 > np.mean(closes[-5:]),
                    "above20": c0 > np.mean(closes[-20:]),
                    "above_wk": c0 > np.mean(closes[-5:]),
                    "vr3": (np.mean(amts[-3:]) / max(np.mean(amts), 1e-9)) if amts else 1.0,
                    "ret5": c0 / closes[-6] - 1 if len(closes) > 6 else 0.0,
                })
    print(f"[events] {len(events)}")

    def stats(pred, h):
        ex, by = [], {}
        for e in events:
            if not pred(e):
                continue
            i = di.get(e["date"])
            if i is None or i + 1 + h >= len(days):
                continue
            ed, xd = days[i+1], days[i+1+h]
            q0 = (mkt.get(ed) or {}).get(e["code"]); q1 = (mkt.get(xd) or {}).get(e["code"])
            if not q0 or not q1:
                continue
            try:
                v = float(q1["open"])/float(q0["open"]) - 1 - (iopen[xd]/iopen[ed] - 1)
            except (KeyError, TypeError, ValueError):
                continue
            if np.isfinite(v):
                ex.append(v); by.setdefault(e["date"][:4], []).append(v)
        if len(ex) < 80:
            return None
        a = np.array(ex)
        return {"n": len(a), "win": round(float((a > 0).mean()*100), 1),
                "mean": round(float(a.mean()*100), 3),
                "t": round(float(a.mean()/(a.std(ddof=1)/np.sqrt(len(a)))), 2),
                "by_year": {y: round(float(np.mean(v)*100), 3) for y, v in sorted(by.items())}}

    rules = {
        "全部中军": lambda e: True,
        "跨题材共振(hot>=2)": lambda e: e["hot_themes"] >= 2,
        "站上5日线": lambda e: e["above5"],
        "站上20日线": lambda e: e["above20"],
        "近3日缩量(vr3<0.9)": lambda e: e["vr3"] < 0.9,
        "5日跌(反转)": lambda e: e["ret5"] < 0,
        "共振+站上5日线": lambda e: e["hot_themes"] >= 2 and e["above5"],
        "共振+缩量": lambda e: e["hot_themes"] >= 2 and e["vr3"] < 0.9,
        "站上5日线+缩量": lambda e: e["above5"] and e["vr3"] < 0.9,
    }
    res = {}
    for name, pred in rules.items():
        for h in (1, 3):
            s = stats(pred, h)
            if s:
                res[f"{name}_h{h}"] = s
        a = res.get(f"{name}_h1"); b = res.get(f"{name}_h3")
        print(name, "| h1:", a and (a["mean"], a["t"], a["win"]), "| h3:", b and (b["mean"], b["t"], b["win"]))
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

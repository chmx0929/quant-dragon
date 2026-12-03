#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中军 + 盘中风格过滤：T+1 10:00 用分钟数据判断风格跷跷板，决定买/不买。

与之前版本的区别：入场价用 10:00 价（c10），出场用次日/第 N 日开盘。
风格过滤：红利早盘明显强（spread > +0.4%）→ 不买科技；科技明显强（< -0.4%）→ 不买红利。
输出：research/rebuild/strategy_zj_seesaw.json
"""
from __future__ import annotations
import argparse, json, pickle, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
CACHE = ROOT / "data/backtest/cache/marketx_20220104_20261127.pkl"
KPL = ROOT / "data/backtest/cache/kpl_by_code_20240102_20261009.pkl"
IND = ROOT / "research/selection_lab/industry_map.pkl"
AGG = ROOT / "data" / "mins" / "agg5_20240102_20261127.pkl"
OUT = ROOT / "research/rebuild/strategy_zj_seesaw.json"
COST = 0.0026
DIV = {"银行", "保险", "煤炭开采", "火力发电", "水力发电", "新型电力", "石油开采",
       "石油加工", "全国地产", "区域地产", "房产服务", "建筑工程", "水运", "白酒"}
TECH = {"半导体", "元器件", "通信设备", "软件服务", "互联网", "IT设备", "电气设备",
        "电信运营", "影视音像", "专用机械"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hold", type=int, default=1)
    ap.add_argument("--thr", type=float, default=0.4, help="风格差阈值（百分点）")
    ap.add_argument("--filter", type=int, default=1)
    a = ap.parse_args()
    mkt = {str(k): v for k, v in pickle.loads(CACHE.read_bytes()).items()}
    kpl = pickle.loads(KPL.read_bytes())
    ind = pickle.loads(IND.read_bytes())
    agg = pickle.loads(AGG.read_bytes())
    best = None
    for p in (ROOT / "data" / "alt").glob("limits_*.pkl"):
        m = re.fullmatch(r"limits_(\d{8})-(\d{8})\.pkl", p.name)
        if m and (best is None or m.group(2) > best[0]):
            best = (m.group(2), p)
    lim = pickle.loads(best[1].read_bytes())
    days = [d for d in sorted(mkt) if "20240102" <= d <= "20261009"]
    di = {d: i for i, d in enumerate(days)}

    # 每日 10:00 风格差
    spread = {}
    for d in days:
        rec = agg.get(d) or {}
        div, tech = [], []
        for c, v in rec.items():
            s = ind.get(c)
            if not s or v["o"] <= 0:
                continue
            r = v["c10"]/v["o"] - 1
            if s in DIV:
                div.append(r)
            elif s in TECH:
                tech.append(r)
        if len(div) >= 5 and len(tech) >= 20:
            spread[d] = (float(np.mean(div)) - float(np.mean(tech))) * 100

    trades = []
    for i in range(25, len(days) - a.hold - 2):
        d = days[i]
        ed = days[i+1]
        rec = kpl.get(d)
        if not rec:
            continue
        lrec = lim.get(d) or {}
        themes = defaultdict(list)
        for c, ts in rec.items():
            for t in ts:
                themes[t].append(c)
        cands = []
        for t, members in themes.items():
            heat = sum(1 for c in members if c in lrec)
            if heat < 2:
                continue
            pool = []
            for c in members:
                if c in lrec:
                    continue
                q = (mkt.get(d) or {}).get(c)
                if not q:
                    continue
                amt = float(q.get("amount") or 0) * 1000.0
                if amt < 5e7:
                    continue
                pool.append((amt, c))
            pool.sort(reverse=True)
            for amt, c in pool[:3]:
                closes = [float(((mkt.get(days[k]) or {}).get(c) or {}).get("close") or np.nan)
                          for k in range(i-5, i+1)]
                if len(closes) < 6 or not np.isfinite(closes).all():
                    continue
                if closes[-1]/closes[0] - 1 >= 0:
                    continue
                cands.append({"code": c, "heat": heat, "amt": amt})
        if not cands:
            continue
        cands.sort(key=lambda x: (-x["heat"], -x["amt"]))
        sp = spread.get(ed)
        if a.filter and sp is None:
            continue
        for cand in cands[:3]:
            c = cand["code"]
            av = (agg.get(ed) or {}).get(c)
            if not av:
                continue
            style = "div" if ind.get(c) in DIV else ("tech" if ind.get(c) in TECH else "other")
            if a.filter and sp is not None:
                if style == "tech" and sp > a.thr:
                    continue
                if style == "div" and sp < -a.thr:
                    continue
            xd = days[i+1+a.hold]
            q1 = (mkt.get(xd) or {}).get(c)
            if not q1:
                continue
            try:
                e = float(av["c10"]); x = float(q1["open"])
            except (KeyError, TypeError, ValueError):
                continue
            if e <= 0:
                continue
            net = x/e - 1 - COST
            trades.append({"date": ed, "code": c, "net": net, "style": style})
            break          # 每日最多 1 只
    if not trades:
        print("no trades"); return 2
    by = {}
    for t in trades:
        by.setdefault(t["date"][:4], []).append(t)
    yearly = {}
    for y, ts in sorted(by.items()):
        eq = 1.0
        for t in ts:
            eq *= (1 + t["net"])
        yearly[y] = {"n": len(ts), "cum": round((eq-1)*100, 2),
                     "mean": round(float(np.mean([t["net"] for t in ts]))*100, 3),
                     "win": round(float(np.mean([t["net"] > 0 for t in ts])*100), 1)}
    allv = np.array([t["net"] for t in trades])
    res = {"hold": a.hold, "thr": a.thr, "filter": bool(a.filter), "n": len(trades),
           "mean": round(float(allv.mean())*100, 3),
           "t": round(float(allv.mean()/(allv.std(ddof=1)/np.sqrt(len(allv)))), 2),
           "win": round(float((allv > 0).mean()*100), 1), "by_year": yearly}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

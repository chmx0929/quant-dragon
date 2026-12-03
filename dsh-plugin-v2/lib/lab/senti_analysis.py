#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""情绪分与「未来收益 / 策略交易结果」的分层统计（插件侧实验，只读）。"""
from __future__ import annotations

import json
import pickle
import sys
from pathlib import Path

LAB = Path(__file__).resolve().parent
ROOT = LAB.parents[2]
CACHE = ROOT / "data" / "backtest" / "cache"


def bucket(v: int) -> str:
    return "0-19" if v < 20 else "20-39" if v < 40 else "40-59" if v < 60 else "60-79" if v < 80 else "80+"


def main() -> int:
    senti = json.loads((LAB / "sentiment_hist.json").read_text(encoding="utf-8"))["rows"]
    mkt_path = sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1]
    mkt = pickle.loads(mkt_path.read_bytes())
    days = sorted(mkt)
    # marketx 缓存不含指数；用全市场等权日收益（pct_chg 均值）作为市场收益代理。
    mret = []
    for d in days:
        vals = [float(q.get("pct_chg") or 0.0) for q in mkt[d].values() if q.get("pct_chg") is not None]
        mret.append((sum(vals) / len(vals) / 100.0) if vals else float("nan"))
    cum = [1.0]
    for x in mret:
        cum.append(cum[-1] * (1 + (x if x == x else 0.0)))
    smap = {r["date"]: r for r in senti}
    # 未来 3 日上证收益（信号日收盘 → 3 个交易日后收盘），以及次日收益
    stats = {}
    for i, d in enumerate(days):
        r = smap.get(d)
        # cum[j] = 截至第 j-1 个交易日收盘的净值 ⇒ E_i = cum[i+1]
        if r is None or i + 4 >= len(cum):
            continue
        f3 = cum[i + 4] / cum[i + 1] - 1
        f1 = cum[i + 2] / cum[i + 1] - 1
        b = bucket(r["score"])
        s = stats.setdefault(b, {"n": 0, "f3": [], "f1": []})
        s["n"] += 1
        s["f3"].append(f3)
        if f1 is not None:
            s["f1"].append(f1)
    print("== 情绪分 → 全市场等权未来收益（全样本 %d 天）" % len(days))
    for b in ("0-19", "20-39", "40-59", "60-79", "80+"):
        s = stats.get(b)
        if not s:
            continue
        f3 = sum(s["f3"]) / len(s["f3"]) * 100
        w3 = sum(1 for x in s["f3"] if x > 0) / len(s["f3"]) * 100
        f1 = sum(s["f1"]) / len(s["f1"]) * 100 if s["f1"] else float("nan")
        print(f"  {b:>5}  n={s['n']:>4}  次日 {f1:+.3f}%  未来3日 {f3:+.3f}%  3日胜率 {w3:.1f}%")
    # 基线交易
    bt = Path(sys.argv[1]) if len(sys.argv) > 1 else (LAB / "bt_baseline.json")
    if bt.exists():
        data = json.loads(bt.read_text(encoding="utf-8"))
        trades = data.get("trades") or []
        print(f"\n== 基线交易 {len(trades)} 笔 → 按建仓日情绪分分层")
        # 交易记录里的 d 是**买入日**（信号日次日开盘）；情绪分要用信号日（前一日）
        dpos = {d: i for i, d in enumerate(days)}
        groups = {}
        sigs = {}
        for t in trades:
            i = dpos.get(t["d"])
            if i is None or i == 0:
                continue
            sig = days[i - 1]
            r = smap.get(sig)
            if r is None:
                continue
            groups.setdefault(bucket(r["score"]), []).append(t)
            sigs[t["d"] + t["c"]] = r["score"]
        for b in ("0-19", "20-39", "40-59", "60-79", "80+"):
            g = groups.get(b)
            if not g:
                continue
            n = len(g)
            win = sum(1 for t in g if t["ret"] > 0) / n * 100
            mean = sum(t["ret"] for t in g) / n
            print(f"  {b:>5}  n={n:>3}  胜率 {win:5.1f}%  均值 {mean:+.3f}%  合计 {sum(t['ret'] for t in g):+.2f}%")
        # 分位三分组
        print("\n== 三分组（低/中/高）")
        rows = [(smap[days[dpos[t["d"]] - 1]]["score"], t) for t in trades if t["d"] in dpos and dpos[t["d"]] > 0]
        rows.sort(key=lambda x: x[0])
        k = len(rows) // 3
        for name, part in (("低", rows[:k]), ("中", rows[k:2*k]), ("高", rows[2*k:])):
            if not part:
                continue
            n = len(part)
            win = sum(1 for _, t in part if t["ret"] > 0) / n * 100
            mean = sum(t["ret"] for _, t in part) / n
            print(f"  {name}  n={n:>3}  分数区间 {part[0][0]}~{part[-1][0]}  胜率 {win:5.1f}%  均值 {mean:+.3f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())
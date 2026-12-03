#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""执行口径扫描：持有天数 × 止损 × 退出时点 × 信号过滤（2026-11-26）。

背景：台账 8 笔亏 6 笔、累计 −37%，用户要求优化。
本脚本用生产同源的 plan 信号（每日 excess_score 第一）做参数扫描，
按年拆分看**稳健性**（避免又在单窗口上选一个过拟合配置）。

规则：T+1 开盘买（或挂 -2% 限价）；持有 H 个交易日后开盘/收盘卖；
可选止损（盘中 low 触发，跳空按开盘价）；3 槽位等权、单边 13bp。
输出：data/backtest/exec_sweep.json
"""
from __future__ import annotations

import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "backtest" / "exec_sweep.json"
COST = 0.0013
SLOTS = 3


def load():
    plan = pickle.loads((CACHE / "plan_g_3.5_4.0_pt1.pkl").read_bytes())["plan"]
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    return plan, mkt, sorted(mkt)


def build_signals(plan, days, min_excess=None):
    a_days = [d for d in days if d >= "20240102"]
    idx = {d: i for i, d in enumerate(days)}
    out = {}
    for i, rows in sorted(plan.items()):
        if not rows or i >= len(a_days):
            continue
        best = sorted(rows, key=lambda r: -(r.get("excess_score") or -9e9))[0]
        if min_excess is not None and float(best.get("excess_score") or -9e9) <= min_excess:
            continue
        j = idx[a_days[i]]
        if j + 1 >= len(days):
            continue
        out.setdefault(days[j + 1], []).append(str(best.get("code")))
    return out


def sim(sig, mkt, days, hold, stop_pct, exit_mode, limit_pct=None):
    by_day = sig
    slots = [{"eq": 1.0 / SLOTS, "pos": None} for _ in range(SLOTS)]
    trades = []
    curve = []
    for d in days:
        # 1) 到期卖出 / 止损
        for sl in slots:
            p = sl["pos"]
            if not p:
                continue
            bar = (mkt.get(d) or {}).get(p["code"]) or {}
            try:
                o = float(bar["open"]); lo = float(bar["low"]); cl = float(bar["close"])
            except (KeyError, TypeError, ValueError):
                continue
            px = None
            if stop_pct and lo <= p["entry"] * (1 - stop_pct / 100):
                px = min(o, p["entry"] * (1 - stop_pct / 100))
            elif d == p["exit_day"]:
                px = cl if exit_mode == "close" else o
            if px is not None:
                r = px / p["entry"] - 1 - COST * 2
                sl["eq"] *= (1 + r)
                trades.append({"code": p["code"], "buy": p["buy_day"], "ret": r, "year": p["buy_day"][:4]})
                sl["pos"] = None
        # 2) 买入
        for code in by_day.get(d, []):
            free = [x for x in slots if x["pos"] is None]
            if not free:
                break
            bar = (mkt.get(d) or {}).get(code) or {}
            try:
                o = float(bar["open"]); lo = float(bar["low"])
            except (KeyError, TypeError, ValueError):
                continue
            entry = o
            if limit_pct is not None:
                lim = o * (1 - limit_pct)
                if lo > lim + 1e-9:
                    continue
                entry = lim
            # 退出日 = 买入日之后第 hold 个交易日
            from bisect import bisect_left
            i0 = bisect_left(days, d)
            k = i0 + hold
            if k >= len(days):
                continue
            free[0]["pos"] = {"code": code, "entry": entry, "buy_day": d, "exit_day": days[k]}
        curve.append((d, sum(x["eq"] for x in slots)))
    return trades, curve


def stats(trades, curve):
    if not trades:
        return {"n": 0, "by_year": {}}
    rets = [t["ret"] for t in trades]
    peak, mdd = 0.0, 0.0
    for _, v in curve:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak if peak else 0)
    by = {}
    for y in sorted({t["year"] for t in trades}):
        rr = [t["ret"] for t in trades if t["year"] == y]
        by[y] = round(100 * sum(rr) / len(rr), 2)
    return {"n": len(trades), "mean_pct": round(100 * sum(rets) / len(rets), 3),
            "win_pct": round(100 * sum(1 for r in rets if r > 0) / len(rets), 1),
            "total_pct": round((curve[-1][1] - 1) * 100, 2) if curve else 0.0,
            "mdd_pct": round(mdd * 100, 2), "by_year": by}


def main():
    plan, mkt, days = load()
    days = [d for d in days if d >= "20240102"]
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"), "configs": {}}
    print("%-28s %5s %7s %7s %8s %7s  %s" % ("配置", "n", "均笔%", "胜率%", "累计%", "回撤%", "分年均笔"))
    for min_excess in (None, 0.0):
        sig = build_signals(plan, days, min_excess=min_excess)
        for hold in (1, 2, 3, 5):
            for stop in (0, 5, 8, 10):
                for ex in ("open",):
                    trades, curve = sim(sig, mkt, days, hold, stop, ex)
                    st = stats(trades, curve)
                    st.setdefault("mean_pct", 0.0)
                    st.setdefault("win_pct", 0.0)
                    st.setdefault("total_pct", 0.0)
                    st.setdefault("mdd_pct", 0.0)
                    key = "hold%d_stop%d_%s_ex%s" % (hold, stop, ex, "pos" if min_excess == 0.0 else "all")
                    st.update({"hold": hold, "stop": stop, "exit": ex,
                               "min_excess": min_excess})
                    out["configs"][key] = st
                    yrs = " ".join("%s:%+.1f" % (y, v) for y, v in st["by_year"].items())
                    print("%-28s %5d %7.3f %7.1f %8.2f %7.2f  %s" % (
                        key, st["n"], st["mean_pct"], st["win_pct"], st["total_pct"], st["mdd_pct"], yrs))
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
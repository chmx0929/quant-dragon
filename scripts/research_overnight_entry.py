#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隔夜美股条件挂单回测 v2（2026-11-17）。

规则：
  - 若隔夜美股下跌（< trigger）⇒ 挂 -depth 限价单（相对当日开盘价），当日 low 未触及则不成交；
  - 否则（含美股上涨）⇒ 开盘价买入。
  - 持有 3 个交易日、第 3 日开盘卖；3 槽位、每槽 1/3 资金、单边成本 13bp。

对照：baseline = 无条件开盘买（trigger=-999，永不触发限价）。
输出：data/backtest/overnight_entry_sweep.json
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
OUT = ROOT / "data" / "backtest" / "overnight_entry_sweep.json"
COST = 0.0013
SLOTS = 3
HOLD = 3


def load_us_series():
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    df = pro.index_global(ts_code="IXIC", start_date="20240101", end_date="20261231")
    out = {}
    for _, r in df.iterrows():
        try:
            out[str(r["trade_date"])] = float(r["pct_chg"])
        except (TypeError, ValueError):
            continue
    return dict(sorted(out.items()))


def us_ret_before(us, day):
    prev = None
    for d, v in us.items():
        if d >= day:
            break
        prev = v
    return prev


def build_signals(plan, days):
    a_days = [d for d in days if d >= "20240102"]
    idx = {d: i for i, d in enumerate(days)}
    sig = []
    for i, rows in sorted(plan.items()):
        if not rows or i >= len(a_days):
            continue
        d0 = a_days[i]
        j = idx[d0]
        if j + 1 + HOLD >= len(days):
            continue
        best = sorted(rows, key=lambda r: -(r.get("excess_score") or -9e9))[0]
        sig.append({"signal_day": d0, "buy_day": days[j + 1],
                    "exit_day": days[j + 1 + HOLD], "code": best.get("code")})
    return sig


def run_variant(sig, mkt, us, days, *, trigger=-999.0, depth=0.02, ref="open", mode="limit"):
    """3 槽位净值模拟；返回 (trades, equity_curve, n_skipped_no_fill)。"""
    by_buy = {}
    for s in sig:
        by_buy.setdefault(s["buy_day"], []).append(s)
    slots = [{"eq": 1.0 / SLOTS, "busy": None} for _ in range(SLOTS)]
    trades = []
    no_fill = 0
    curve = []
    for d in days:
        # 1) 到期卖出（开盘价）
        for sl in slots:
            if sl["busy"] and sl["busy"]["exit_day"] == d:
                sl["eq"] *= (1 + sl["busy"]["ret"])
                sl["busy"] = None
        # 2) 当日买入
        for s in by_buy.get(d, []):
            free = [x for x in slots if x["busy"] is None]
            if not free:
                continue
            bar = mkt.get(d, {}).get(s["code"])
            xbar = mkt.get(s["exit_day"], {}).get(s["code"])
            if not bar or not xbar:
                continue
            try:
                o = float(bar["open"]); lo = float(bar["low"]); pre = float(bar.get("pre_close") or 0)
                exit_px = float(xbar["open"])
            except (KeyError, TypeError, ValueError):
                continue
            u = us_ret_before(us, d)
            entry = o
            if u is not None and u < trigger:
                if mode == "skip":
                    no_fill += 1
                    continue
                base = o if ref == "open" else (pre if pre > 0 else o)
                limit = base * (1 - depth)
                if lo > limit + 1e-9:
                    no_fill += 1
                    continue
                entry = limit
            ret = exit_px / entry - 1 - COST * 2
            free[0]["busy"] = {"exit_day": s["exit_day"], "ret": ret,
                               "reason": ("limit" if entry < o - 1e-9 else "open")}
            trades.append({"buy_day": d, "code": s["code"], "us": u,
                           "entry": round(entry, 3), "ret": ret, "year": d[:4],
                           "how": ("限价" if entry < o - 1e-9 else "开盘")})
        # 3) 记录净值
        eq = 0.0
        for sl in slots:
            if sl["busy"]:
                xbar = mkt.get(d, {}).get("__none__")
                eq += sl["eq"]
            else:
                eq += sl["eq"]
        curve.append((d, eq))
    return trades, curve, no_fill


def summarize(trades, curve, no_fill, total_signals):
    rets = [t["ret"] for t in trades]
    peak, mdd = 0.0, 0.0
    for _, v in curve:
        peak = max(peak, v)
        if peak > 0:
            mdd = max(mdd, (peak - v) / peak * 100)
    by_year = {}
    for y in sorted({t["year"] for t in trades}):
        rr = [t["ret"] for t in trades if t["year"] == y]
        by_year[y] = {"n": len(rr), "mean_pct": round(100 * sum(rr) / len(rr), 3),
                      "win_pct": round(100 * sum(1 for r in rr if r > 0) / len(rr), 1)}
    return {"n_trades": len(trades), "n_no_fill": no_fill,
            "fill_pct": round(100 * len(trades) / max(total_signals, 1), 1),
            "mean_pct": round(100 * sum(rets) / len(rets), 3) if rets else None,
            "win_pct": round(100 * sum(1 for r in rets if r > 0) / len(rets), 1) if rets else None,
            "total_pct": round((curve[-1][1] - 1) * 100, 2) if curve else None,
            "mdd_pct": round(mdd, 2), "by_year": by_year}


def main():
    plan_pkl = CACHE / "plan_g_3.5_4.0_pt1.pkl"
    mkt_pkl = sorted(CACHE.glob("marketx_20240102_*.pkl"))[-1]
    plan = pickle.loads(plan_pkl.read_bytes())["plan"]
    mkt = pickle.loads(mkt_pkl.read_bytes())
    days = sorted(mkt)
    us = load_us_series()
    sig = build_signals(plan, days)
    print("信号", len(sig), "| 行情", mkt_pkl.name)
    variants = [
        ("baseline", "无条件开盘买", {"trigger": -999.0, "depth": 0.02}),
        ("us_0_2", "美股跌就挂-2%", {"trigger": -0.0001, "depth": 0.02}),
        ("us_1_2", "美股跌>1%才挂-2%", {"trigger": -1.0, "depth": 0.02}),
        ("us_0_1", "美股跌就挂-1%", {"trigger": -0.0001, "depth": 0.01}),
        ("us_0_3", "美股跌就挂-3%", {"trigger": -0.0001, "depth": 0.03}),
        ("us_0_4", "美股跌就挂-4%", {"trigger": -0.0001, "depth": 0.04}),
        ("us_0_5", "美股跌就挂-5%", {"trigger": -0.0001, "depth": 0.05}),
        ("us_1_2_pre", "美股跌>1%·按昨收-2%", {"trigger": -1.0, "depth": 0.02, "ref": "pre_close"}),
        ("us_skip", "美股跌就空仓", {"trigger": -0.0001, "mode": "skip"}),
    ]
    rows = []
    for key, label, kw in variants:
        trades, curve, no_fill = run_variant(sig, mkt, us, days, **kw)
        m = summarize(trades, curve, no_fill, len(sig))
        m.update({"key": key, "label": label})
        rows.append(m)
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "signals": len(sig), "market": mkt_pkl.name, "hold": HOLD, "slots": SLOTS,
           "rule": "T+1 开盘或挂-限价；持 3 日开盘卖；成本 2x13bp；限价按当日 low 判成交",
           "variants": rows}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("%-12s %-20s %5s %6s %8s %8s %9s %8s  %s" % (
        "key", "说明", "n", "成交%", "均笔%", "胜率%", "累计%", "回撤%", "分年"))
    for r in rows:
        yrs = " ".join("%s:%+.1f%%" % (y, v["mean_pct"]) for y, v in r["by_year"].items())
        print("%-12s %-20s %5d %6.1f %8.3f %8.1f %9.2f %8.2f  %s" % (
              r["key"], r["label"], r["n_trades"], r["fill_pct"], r["mean_pct"],
              r["win_pct"], r["total_pct"], r["mdd_pct"], yrs))
    # 诊断：baseline 里「美股跌 vs 涨」两组的均笔，区分「择时」与「限价」贡献
    def _subset(dip=None):
        rets = []
        for s in sig:
            bar = mkt.get(s["buy_day"], {}).get(s["code"])
            xbar = mkt.get(s["exit_day"], {}).get(s["code"])
            if not bar or not xbar:
                continue
            try:
                o = float(bar["open"]); lo = float(bar["low"]); x = float(xbar["open"])
            except (KeyError, TypeError, ValueError):
                continue
            u = us_ret_before(us, s["buy_day"])
            if u is None or u >= 0:
                continue
            if dip is None:
                rets.append(x / o - 1 - COST * 2)
            else:
                lim = o * (1 - dip)
                if lo > lim + 1e-9:
                    continue
                rets.append(x / lim - 1 - COST * 2)
        if not rets:
            return None
        return {"n": len(rets), "mean_pct": round(100 * sum(rets) / len(rets), 3),
                "win_pct": round(100 * sum(1 for r in rets if r > 0) / len(rets), 1)}
    dip_stats = {"open": _subset(None), "dip_1": _subset(0.01),
                 "dip_2": _subset(0.02), "dip_3": _subset(0.03),
                 "dip_4": _subset(0.04), "dip_5": _subset(0.05)}
    out["dip_subset_on_us_down_days"] = dip_stats
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    trades, _, _ = run_variant(sig, mkt, us, days, trigger=-999.0, depth=0.02)
    down = [t["ret"] for t in trades if t["us"] is not None and t["us"] < 0]
    up = [t["ret"] for t in trades if t["us"] is not None and t["us"] >= 0]
    print("诊断（无条件开盘买）：美股跌组 n=%d 均笔 %.3f%% 胜率 %.1f%% | 美股涨组 n=%d 均笔 %.3f%% 胜率 %.1f%%" % (
        len(down), 100 * sum(down) / max(len(down), 1),
        100 * sum(1 for r in down if r > 0) / max(len(down), 1),
        len(up), 100 * sum(up) / max(len(up), 1),
        100 * sum(1 for r in up if r > 0) / max(len(up), 1)))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
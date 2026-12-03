#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「隔夜美股涨才开盘买」过滤器回测（2026-11-17）。

问题：盘前推荐固定「次日开盘价买」，但只挑**隔夜美股上涨**的日子做，是不是更好？
做法：对多个 plan 代理（不同几何）分别算 open→open(T+3) 收益，按美股分桶统计，
      并用 Welch t 检验判断「涨日 vs 跌日」的差异是否显著；再算槽位净值/回撤。
输出：data/backtest/us_filter_sweep.json
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

CACHE = ROOT / "data" / "backtest" / "cache"
OUT = ROOT / "data" / "backtest" / "us_filter_sweep.json"
COST, SLOTS, HOLD = 0.0013, 3, 3
PLANS = [
    "plan_g_3.5_4.0_pt1.pkl",
    "plan_g_4.5_5.0_pt1.pkl",
    "plan_g_1.8_4.0_pt3.pkl",
]


def load_us():
    """纳指日涨跌幅；优先读本地缓存（避免频繁打接口被限流）。"""
    cache = CACHE / "us_ixic.pkl"
    if cache.exists():
        try:
            return dict(sorted(pickle.loads(cache.read_bytes()).items()))
        except (OSError, pickle.UnpicklingError) as e:  # noqa: BLE001
            print("[us_filter] 缓存读取失败（%s），改为重新拉取" % type(e).__name__,
                  file=sys.stderr)
    import tushare as ts
    from config.settings import tushare_token
    pro = ts.pro_api(tushare_token())
    df = pro.index_global(ts_code="IXIC", start_date="20240101", end_date="20261231")
    out = {}
    for _, r in (df.iterrows() if df is not None and len(df) else []):
        try:
            out[str(r["trade_date"])] = float(r["pct_chg"])
        except (TypeError, ValueError):
            continue
    if len(out) < 100:
        print("[us_filter] ⚠ 纳指序列过短（%d 行），可能被限流；稍后重试" % len(out),
              file=sys.stderr)
        return {}
    out = dict(sorted(out.items()))
    cache.write_bytes(pickle.dumps(out))
    return out


def us_before(us, day):
    prev = None
    for d, v in us.items():
        if d >= day:
            break
        prev = v
    return prev


def signals(plan, days):
    a_days = [d for d in days if d >= "20240102"]
    idx = {d: i for i, d in enumerate(days)}
    out = []
    for i, rows in sorted(plan.items()):
        if not rows or i >= len(a_days):
            continue
        j = idx[a_days[i]]
        if j + 1 + HOLD >= len(days):
            continue
        best = sorted(rows, key=lambda r: -(r.get("excess_score") or -9e9))[0]
        out.append({"buy": days[j + 1], "exit": days[j + 1 + HOLD], "code": best.get("code")})
    return out


def trade_table(sig, mkt, us):
    rows = []
    for s in sig:
        b = mkt.get(s["buy"], {}).get(s["code"])
        x = mkt.get(s["exit"], {}).get(s["code"])
        if not b or not x:
            continue
        try:
            o = float(b["open"]); o2 = float(x["open"])
        except (KeyError, TypeError, ValueError):
            continue
        u = us_before(us, s["buy"])
        rows.append({"buy": s["buy"], "ret": o2 / o - 1 - COST * 2, "us": u,
                     "year": s["buy"][:4], "exit": s["exit"], "code": s["code"]})
    return rows


def welch(a, b):
    na, nb = len(a), len(b)
    if na < 2 or nb < 2:
        return None, None
    ma, mb = sum(a) / na, sum(b) / nb
    va = sum((x - ma) ** 2 for x in a) / (na - 1)
    vb = sum((x - mb) ** 2 for x in b) / (nb - 1)
    se = math.sqrt(va / na + vb / nb)
    if se == 0:
        return None, None
    t = (ma - mb) / se
    df = (va / na + vb / nb) ** 2 / ((va / na) ** 2 / (na - 1) + (vb / nb) ** 2 / (nb - 1))
    # 双侧 p（正态近似，df>30 足够）
    p = 2 * (1 - 0.5 * (1 + math.erf(abs(t) / math.sqrt(2))))
    return t, p


def equity(rows, days, keep):
    by_day = {}
    for r in rows:
        if keep(r):
            by_day.setdefault(r["buy"], []).append(r)
    slots = [{"eq": 1 / SLOTS, "busy": None} for _ in range(SLOTS)]
    curve = []
    for d in days:
        for sl in slots:
            if sl["busy"] and sl["busy"]["exit"] == d:
                sl["eq"] *= (1 + sl["busy"]["ret"])
                sl["busy"] = None
        for r in by_day.get(d, []):
            free = [x for x in slots if x["busy"] is None]
            if not free:
                break
            free[0]["busy"] = r
        curve.append((d, sum(s["eq"] for s in slots)))
    peak, mdd = 0.0, 0.0
    for _, v in curve:
        peak = max(peak, v)
        mdd = max(mdd, (peak - v) / peak * 100 if peak else 0)
    return (curve[-1][1] - 1) * 100, mdd


def main():
    us = load_us()
    mkt = pickle.loads(sorted(CACHE.glob("marketx_20240102_*.pkl"))[-1].read_bytes())
    days = sorted(mkt)
    result = {"generated_at": datetime.now().isoformat(timespec="seconds"), "plans": {}}
    for name in PLANS:
        p = CACHE / name
        if not p.exists():
            continue
        plan = pickle.loads(p.read_bytes())["plan"]
        rows = trade_table(signals(plan, days), mkt, us)
        up = [r["ret"] for r in rows if r["us"] is not None and r["us"] > 0]
        dn = [r["ret"] for r in rows if r["us"] is not None and r["us"] <= 0]
        t, pv = welch(up, dn)
        buckets = {}
        edges = [(-99, -1.0), (-1.0, -0.5), (-0.5, 0.0), (0.0, 0.5), (0.5, 1.0), (1.0, 99)]
        for lo, hi in edges:
            rr = [r["ret"] for r in rows if r["us"] is not None and lo <= r["us"] < hi]
            if rr:
                buckets["%+.1f~%+.1f" % (lo if lo > -99 else -9, hi if hi < 99 else 9)] = {
                    "n": len(rr), "mean_pct": round(100 * sum(rr) / len(rr), 3),
                    "win_pct": round(100 * sum(1 for x in rr if x > 0) / len(rr), 1)}
        variants = {}
        for key, label, keep in [
            ("all", "全部买（对照）", lambda r: True),
            ("us_up", "仅美股涨日买", lambda r: r["us"] is not None and r["us"] > 0),
            ("us_up_05", "仅美股涨>0.5%", lambda r: r["us"] is not None and r["us"] > 0.5),
            ("us_up_1", "仅美股涨>1%", lambda r: r["us"] is not None and r["us"] > 1.0),
            ("us_gt_m05", "美股跌<0.5%也买", lambda r: r["us"] is not None and r["us"] > -0.5),
            ("us_gt_m1", "美股跌<1%也买", lambda r: r["us"] is not None and r["us"] > -1.0),
        ]:
            kept = [r for r in rows if keep(r)]
            if not kept:
                continue
            rets = [r["ret"] for r in kept]
            total, mdd = equity(rows, days, keep)
            variants[key] = {"label": label, "n": len(kept),
                             "fill_pct": round(100 * len(kept) / max(len(rows), 1), 1),
                             "mean_pct": round(100 * sum(rets) / len(rets), 3),
                             "win_pct": round(100 * sum(1 for x in rets if x > 0) / len(rets), 1),
                             "total_pct": round(total, 2), "mdd_pct": round(mdd, 2)}
        result["plans"][name] = {"n_signals": len(rows), "up_vs_down": {
            "up": {"n": len(up), "mean_pct": round(100 * sum(up) / len(up), 3) if up else None},
            "down": {"n": len(dn), "mean_pct": round(100 * sum(dn) / len(dn), 3) if dn else None},
            "welch_t": round(t, 2) if t else None, "p": round(pv, 4) if pv is not None else None},
            "buckets": buckets, "variants": variants}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, blk in result["plans"].items():
        ud = blk["up_vs_down"]
        print("==", name, "信号", blk["n_signals"])
        print("  涨日 n=%d 均笔 %s%% | 跌日 n=%d 均笔 %s%% | Welch t=%s p=%s" % (
              ud["up"]["n"], ud["up"]["mean_pct"], ud["down"]["n"], ud["down"]["mean_pct"],
              ud["welch_t"], ud["p"]))
        for k, v in blk["variants"].items():
            print("  %-10s %-16s n=%4d 均笔 %7.3f%% 胜率 %5.1f%% 累计 %8.2f%% 回撤 %6.2f%%" % (
                  k, v["label"], v["n"], v["mean_pct"], v["win_pct"], v["total_pct"], v["mdd_pct"]))
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
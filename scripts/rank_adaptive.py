# -*- coding: utf-8 -*-
"""排序键的「在线自适应」检验 —— 用已实现的历史收益动态挑排序键（bandit 思路）。

用户想法（2026-11-06）
  「每天盘前推荐一批票，收盘后按实际涨幅回看，据此优化排序策略，类似强化学习」

这确实可做，但形式上是**多臂老虎机（bandit）**而不是 RL：
  每天在 K 个排序键之间选一个（臂），用它在「过去 W 天的日度 rank IC」做置信估计，
  选历史表现最好的臂用于今天。收益为当天 rank-1 票的未来收益。

必须避开的三个坑
  1. **前视偏差**：决定今天的键，只能用 ≤ T-1 的 IC。本实现严格在 t 之前截断。
  2. **样本极少**：每天 1~6 只票，日度 IC 噪音极大 ⇒ IC 均值需多天累积才可用。
  3. **过度反应**：用最近几天表现选臂 ⇒ 追噪音。故测多个窗口 W ∈ {20,60,120}。

对照
  · fixed_<key>：一直用某个固定键（含现行的 ma20_dist）
  · adaptive_W<n>：每 W 天用 trailing IC 选一次臂
  · oracle：事后看哪只最好（上界，不可实现）
  · rand：随机键

用法：python scripts/rank_adaptive.py
"""
from __future__ import annotations

import argparse
import bisect
import random
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B   # noqa: E402

HORIZON = 20


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    n = len(xs)
    if n < 3:
        return None
    def rank(v):
        order = sorted(range(n), key=lambda i: v[i])
        r = [0.0] * n
        i = 0
        while i < n:
            j = i
            while j + 1 < n and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1
            for k2 in range(i, j + 1):
                r[order[k2]] = avg
            i = j + 1
        return r
    rx, ry = rank(xs), rank(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        _c = sorted(B.CACHE_DIR.glob("marketx_*.pkl"))
        a.start = _c[-1].stem.split("_")[1] if _c else "20240102"
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    plan = B.build_plans(days, mkt, lims, th, hist, 1, 3,
                         tp_mult=6.0, stop_mult=12.0, selector_mode="small")

    def _sd(o):
        bh = float(o.get("buy_high") or 0); st = float(o.get("stop") or 0)
        return (bh - st) / bh if bh > 0 else 9.9

    KEYS = {
        "ma20_dist": lambda o: abs(float(o.get("f_ma20") or 0)),
        "stop_dist": _sd,
        "amt_desc": lambda o: -float(o.get("f_amt") or 0),
        "pct_desc": lambda o: -float(o.get("f_pct") or 0),
        "atr_low": lambda o: float(o.get("f_atr") or 9.9),
    }
    rng = random.Random(7)

    # 逐日构建：当日的 rows（含特征与未来收益）+ 各键当日 IC + 各键 rank-1 收益
    per_day: list[dict] = []
    for k, orders in plan.items():
        if not isinstance(k, int) or len(orders) < 3:
            continue
        d = days[k] if 0 <= k < len(days) else None
        j = k + HORIZON
        if not d or j >= len(days):
            continue
        rows = []
        for od in orders:
            bar = (mkt.get(d) or {}).get(od["code"])
            bh = float(od.get("buy_high") or 0)
            b2 = (mkt.get(days[j]) or {}).get(od["code"])
            if not bar or bh <= 0 or not b2 or not b2.get("close"):
                continue
            hh = hist.get(od["code"]); f = {}
            if hh:
                pp = bisect.bisect_left(hh["idx"], k)
                if 0 <= pp < len(hh["idx"]):
                    cl, am, pcv, hi = hh["c"], hh["amt"], hh["pc"], hh["h"]
                    if pp >= 20:
                        m20 = sum(cl[pp - 19:pp + 1]) / 20
                        f["f_ma20"] = (cl[pp] / m20 - 1) * 100 if m20 else 0.0
                    f["f_pct"] = float(pcv[pp] or 0)
                    f["f_amt"] = float(am[pp] or 0)
                    f["f_atr"] = float(od.get("atr") or 0) / float(od.get("entry_mid") or 1) * 100
            rows.append({**od, "fwd": float(b2["close"]) / bh - 1, **f})
        if len(rows) < 3:
            continue
        ics, top1 = {}, {}
        for nm, fn in KEYS.items():
            ordered = sorted(rows, key=fn)
            ic = _spearman(list(range(1, len(ordered) + 1)), [r["fwd"] for r in ordered])
            ics[nm] = ic
            top1[nm] = ordered[0]["fwd"]
        top1["rand"] = sorted(rows, key=lambda _o: rng.random())[0]["fwd"]
        top1["oracle"] = max(r["fwd"] for r in rows)
        per_day.append({"day": d, "ics": ics, "top1": top1,
                        "n": len(rows), "mean": statistics.fmean(r["fwd"] for r in rows)})
    print(f"可用交易日 {len(per_day)}（每日 ≥3 只）")

    def _report(label: str, vals: list[float]) -> None:
        if not vals:
            print(f"{label:22s} —")
            return
        m = statistics.fmean(vals) * 100
        sd = statistics.pstdev(vals) * 100 if len(vals) > 1 else 0.0
        se = sd / (len(vals) ** 0.5) if len(vals) > 1 else 0.0
        wr = sum(1 for x in vals if x > 0) / len(vals) * 100
        print(f"{label:22s}{m:>+8.2f}%{se:>8.2f}{wr:>7.1f}%{len(vals):>7d}")

    print(f"\n{'策略':22s}{'均收益':>8s}{'标准误':>8s}{'胜率':>7s}{'样本':>7s}")
    print("-" * 54)
    for nm in KEYS:
        _report(f"fixed_{nm}", [d["top1"][nm] for d in per_day])
    _report("fixed_rand", [d["top1"]["rand"] for d in per_day])
    _report("oracle（上界不可实现）", [d["top1"]["oracle"] for d in per_day])
    print(f"{'池内等权（照单全买）':22s}{statistics.fmean(d['mean'] for d in per_day)*100:>+7.2f}%"
          f"{'—':>8s}{'—':>7s}{len(per_day):>7d}")

    # ---- 在线自适应：用 trailing W 天 IC 选臂（严格无前视）----
    for W in (20, 60, 120):
        vals, picks = [], []
        for t in range(W, len(per_day)):
            hist_ics = {nm: [] for nm in KEYS}
            for u in range(t - W, t):
                for nm in KEYS:
                    v = per_day[u]["ics"].get(nm)
                    if v is not None:
                        hist_ics[nm].append(v)
            best, best_ic = None, -9e9
            for nm, vs in hist_ics.items():
                if len(vs) >= W * 0.6:
                    m = statistics.fmean(vs)
                    if m > best_ic:
                        best_ic, best = m, nm
            if best is None:
                continue
            vals.append(per_day[t]["top1"][best])
            picks.append(best)
        _report(f"adaptive_W{W}", vals)
        if picks:
            from collections import Counter
            top = Counter(picks).most_common(3)
            print(f"{'':22s}选臂分布: " + "、".join(f"{k}×{v}" for k, v in top))
    return 0


if __name__ == "__main__":
    sys.exit(main())

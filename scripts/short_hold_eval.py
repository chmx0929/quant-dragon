# -*- coding: utf-8 -*-
"""短打口径评估：开盘买入、持有 1/2/3 日，报胜率 / 累计收益 / 回撤 / 净值。

用户目标（2026-11-06）
  「聚焦选股，竞价挂高价保证按开盘价成交，不要买入区间；
    找买入后当天或后几日就大涨的票，追求胜率和累计收益率」

⇒ 评估口径必须换成：
   · 买入价 = 次日**开盘价**（必成交，无滑点假设之外的摩擦）
   · 持有期 = 1 / 2 / 3 个交易日
   · 指标 = 胜率、均值、累计净值、最大回撤、盈亏比
   · 扣成本：双边约 0.16%（佣金 0.025%×2 + 印花税 0.05% 卖出 + 滑点 0.05%）

对每个排序键输出 TOP1 与池内等权的对比。

用法：python scripts/short_hold_eval.py
"""
from __future__ import annotations

import argparse
import bisect
import math
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B   # noqa: E402

COST = 0.0016      # 双边成本（佣金+印花税+滑点）


def _pctrank(vals: list[float]) -> list[float]:
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    r = [0.0] * n
    for pos, i in enumerate(order):
        r[i] = pos / (n - 1) if n > 1 else 0.5
    return r


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        _c = sorted(B.CACHE_DIR.glob("marketx_*.pkl"), key=lambda f: f.stem.split("_")[1])
        a.start = _c[0].stem.split("_")[1] if _c else "20240102"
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

    # 每日取特征
    per_day: list[dict] = []
    for k, orders in plan.items():
        if not isinstance(k, int) or len(orders) < 2:
            continue
        if k + 1 >= len(days):
            continue
        rows = []
        for od in orders:
            b1 = (mkt.get(days[k + 1]) or {}).get(od["code"])
            if not b1:
                continue
            op = float(b1.get("open") or 0)
            if op <= 0:
                continue
            hh = hist.get(od["code"]); f = {}
            if hh:
                pp = bisect.bisect_left(hh["idx"], k)
                if 0 <= pp < len(hh["idx"]):
                    cl, am, hi = hh["c"], hh["amt"], hh["h"]
                    if pp >= 20:
                        m20 = sum(cl[pp - 19:pp + 1]) / 20
                        f["ma20"] = abs(cl[pp] / m20 - 1) * 100 if m20 else 99.0
                    if pp >= 5:
                        a5 = sum(am[pp - 5:pp]) / 5
                        f["vr"] = (am[pp] / a5) if a5 else 1.0
                    f["amt"] = float(am[pp] or 0)
            rows.append({"code": od["code"], "open": op, **f})
        if len(rows) < 2:
            continue
        r1, r2, r3 = [], [], []
        for r in rows:
            for H, box in ((1, r1), (2, r2), (3, r3)):
                j = k + 1 + H
                if j >= len(days):
                    box.append(None); continue
                b2 = (mkt.get(days[j]) or {}).get(r["code"])
                box.append((float(b2["close"]) / r["open"] - 1 - COST) if b2 and b2.get("close") else None)
        per_day.append({"day": days[k + 1], "rows": rows, "r1": r1, "r2": r2, "r3": r3})

    def c_all3(rows):
        """贴均线 + 成交额大 + 放量（横截面分位均值）"""
        feats = [
            [abs(float(r.get("ma20") or 99.0)) for r in rows],
            [-float(r.get("amt") or 0) for r in rows],
            [-float(r.get("vr") or 0.0) for r in rows],
        ]
        rks = [_pctrank(f) for f in feats]
        idx = sorted(range(len(rows)), key=lambda i: sum(rk[i] for rk in rks) / 3)
        return [rows[i] for i in idx]

    def c_ma20(rows):
        return sorted(rows, key=lambda r: abs(float(r.get("ma20") or 99.0)))

    def report(label: str, series_by_h: dict[int, list[float]]) -> None:
        print(f"\n{label}")
        print(f"{'持有':>4s}{'笔数':>7s}{'胜率':>8s}{'均收益':>9s}{'中位':>8s}"
              f"{'盈亏比':>8s}{'累计':>10s}{'最大回撤':>10s}")
        for H in (1, 2, 3):
            v = [x for x in series_by_h[H] if x is not None]
            if not v:
                continue
            wr = sum(1 for x in v if x > 0) / len(v) * 100
            mean = statistics.fmean(v) * 100
            med = statistics.median(v) * 100
            wins = [x for x in v if x > 0]
            losses = [x for x in v if x <= 0]
            pl = (statistics.fmean(wins) / abs(statistics.fmean(losses))) if wins and losses else float("nan")
            eq = 1.0
            peak, mdd = 1.0, 0.0
            for x in v:
                eq *= (1 + x)
                peak = max(peak, eq)
                mdd = min(mdd, eq / peak - 1)
            print(f"{H:>4d}{len(v):>7d}{wr:>7.1f}%{mean:>+8.2f}%{med:>+7.2f}%"
                  f"{pl:>8.2f}{(eq-1)*100:>+9.1f}%{mdd*100:>+9.1f}%")

    # ① c_all3 排序第 1 只
    s1 = {1: [], 2: [], 3: []}
    for d in per_day:
        o = c_all3(d["rows"])[0]
        i = d["rows"].index(o)
        for H in (1, 2, 3):
            s1[H].append(d[f"r{H}"][i])
    report("【A】c_all3 排序第 1 只（贴均线+额大+放量）", s1)

    # ② ma20 排序第 1 只（现行键）
    s2 = {1: [], 2: [], 3: []}
    for d in per_day:
        o = c_ma20(d["rows"])[0]
        i = d["rows"].index(o)
        for H in (1, 2, 3):
            s2[H].append(d[f"r{H}"][i])
    report("【B】ma20 排序第 1 只（现行键）", s2)

    # ③ 池内等权
    s3 = {1: [], 2: [], 3: []}
    for d in per_day:
        for H in (1, 2, 3):
            v = [x for x in d[f"r{H}"] if x is not None]
            s3[H].append(statistics.fmean(v) if v else None)
    report("【C】池内等权（全部买）", s3)
    print(f"\n（已扣双边成本 {COST*100:.2f}%；累计为逐日复利，非真实组合仓位）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

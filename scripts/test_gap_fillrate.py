# -*- coding: utf-8 -*-
"""测「外盘大涨日 → 低吸单成交率」。

动机（2026-11-05 讨论）
  外盘隔夜信号对"开盘买入"无用（信号 100% 体现在跳空里，开→收 IC 为负）。
  但系统实际执行是**低吸挂单**（挂买区上沿）。若外盘大涨 → A 股高开 → 挂单高于买区
  ⇒ 当日买不进。若这种情况系统性发生，说明策略在"外盘普涨日"是**系统性缺席**的，
  这本身是一种隐性的负面暴露（涨的时候它不在）。

测什么
  对 2024-01~2026-10 的回测计划（每题材 1 只、低吸路径）：
    · 开盘成交：当日 open ≤ buy_high
    · 盘中有机会：当日 low ≤ buy_high（限价单可挂到）
  按**前一交易日纳指收益**分组（大涨 >+1% / 小涨 0~1% / 小跌 −1~0 / 大跌 <−1%），
  比较各组成交率。

用法：python scripts/test_gap_fillrate.py
"""
from __future__ import annotations

import bisect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B   # noqa: E402


def main() -> int:
    pro = B.TX._pro()
    end, _ = B.resolve_trade_date(None)
    pro_cal = pro.trade_cal(exchange="SSE", start_date="20240102", end_date=end)
    days = sorted(str(d) for d in pro_cal[pro_cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th.values()))
    plan = B.build_plans(days, mkt, lims, th, hist, 1, 3,
                         tp_mult=6.0, stop_mult=12.0, selector_mode="small")
    print(f"计划单 {sum(len(v) for v in plan.values())} 条 / {len(plan)} 天")

    # 纳指隔夜收益 → 映射到 A 股下一交易日
    nd = pro.index_global(ts_code="IXIC", start_date="20231201", end_date=end)
    nd = nd.sort_values("trade_date")
    nd["r"] = nd["close"] / nd["close"].shift(1) - 1
    ad = [int(x) for x in days]
    gap = {}
    for _, row in nd.dropna(subset=["r"]).iterrows():
        j = bisect.bisect_right(ad, int(row["trade_date"]))
        if j < len(ad):
            gap[ad[j]] = float(row["r"])

    buckets = {"大涨 >+1%": [], "小涨 0~1%": [], "小跌 −1~0": [], "大跌 <−1%": []}
    for k, orders in plan.items():
        if not isinstance(k, int) or not orders:
            continue
        d = days[k] if 0 <= k < len(days) else None
        if not d or int(d) not in gap:
            continue
        g = gap[int(d)]
        name = ("大涨 >+1%" if g > 0.01 else "小涨 0~1%" if g > 0 else
                "小跌 −1~0" if g > -0.01 else "大跌 <−1%")
        for od in orders:
            bar = (mkt.get(d) or {}).get(od["code"])
            if not bar:
                continue
            bh = float(od.get("buy_high") or 0)
            if bh <= 0:
                continue
            buckets[name].append((float(bar.get("open") or 0) <= bh,
                                  float(bar.get("low") or 0) <= bh, g))

    print(f"\n{'外盘分组':12s}{'挂单数':>7s}{'开盘即成交':>11s}{'盘中有机会':>11s}")
    print("-" * 44)
    for k in ("大涨 >+1%", "小涨 0~1%", "小跌 −1~0", "大跌 <−1%"):
        v = buckets[k]
        if not v:
            print(f"{k:12s}{0:>7d}{'—':>11s}{'—':>11s}")
            continue
        n = len(v)
        o = sum(1 for a, b, _ in v if a) / n * 100
        lo = sum(1 for a, b, _ in v if b) / n * 100
        print(f"{k:12s}{n:>7d}{o:>10.1f}%{lo:>10.1f}%")
    # ★ 关键追问：那些"没成交"的票（开盘 > 买区上沿），如果按开盘价硬买，后来涨还是跌？
    #   这决定了"缺席"是损失还是规避。
    miss, fill = [], []
    for k, orders in plan.items():
        if not isinstance(k, int) or not orders:
            continue
        d = days[k] if 0 <= k < len(days) else None
        if not d:
            continue
        for od in orders:
            bar = (mkt.get(d) or {}).get(od["code"])
            bh = float(od.get("buy_high") or 0)
            if not bar or bh <= 0:
                continue
            op = float(bar.get("open") or 0)
            if op <= 0:
                continue
            # 未来 20 日收益（按开盘价买入 → T+20 收盘）
            j = k + 20
            if j >= len(days):
                continue
            b2 = (mkt.get(days[j]) or {}).get(od["code"])
            if not b2 or not b2.get("close"):
                continue
            ret = float(b2["close"]) / op - 1
            (fill if op <= bh else miss).append(ret)
    if miss and fill:
        import statistics as st
        print(f"\n【没买到的票 vs 买到的票 · 按开盘价硬买持有 20 日】")
        print(f"  开盘 ≤ 买区（成交）  {len(fill):5d} 笔 · 均 {st.fmean(fill)*100:+.2f}% · 胜率 {sum(1 for x in fill if x>0)/len(fill)*100:.1f}%")
        print(f"  开盘 > 买区（没买到）{len(miss):5d} 笔 · 均 {st.fmean(miss)*100:+.2f}% · 胜率 {sum(1 for x in miss if x>0)/len(miss)*100:.1f}%")
        print(f"  差值 {(st.fmean(miss)-st.fmean(fill))*100:+.2f}pp（正=没买到的更好，说明缺席有代价）")

    allv = [x for v in buckets.values() for x in v]
    n = len(allv)
    print(f"\n合计 {n} 单：开盘成交 {sum(1 for a,b,_ in allv if a)/n*100:.1f}% · "
          f"盘中有机会 {sum(1 for a,b,_ in allv if b)/n*100:.1f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())

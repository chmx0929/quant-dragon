# -*- coding: utf-8 -*-
"""测「挂单池内的排序能力」—— 排第 1 的票，真的比排第 4 的票更好吗？

为什么做这个（2026-11-06 用户质疑）
  昨天测出「只买 1 只」样本外 −6.61%（最差），据此说"不能单押"。
  但用户指出：这**可能是排序能力弱**导致的 —— 如果排第 1 和第 4 的票表现没差别，
  那"分散"只是在掩盖"排序无用"。

  两种解释必须分开：
    A. 排序能力弱  ⇒ 名次 1/2/3/4 的收益无单调性 ⇒ 该改排序键，甚至取消排序
    B. 概率游戏    ⇒ 名次 1 显著优于名次 4，但单票方差极大 ⇒ 应保留排序 + 仍须分散

  判据：
    · 日度 rank IC（名次 vs 未来 20 日收益的 Spearman 相关）显著为负
      （名次越小=越好，故负相关才对）⇒ 排序有效
    · 分组均值随名次单调下降 ⇒ 有效
    · 都做不到 ⇒ 排序无用，现在的"止损距离升序"只是随机的

被测的排序键（系统当前用第 1 个）
  1. stop_dist  —— 止损距离升序（系统定稿口径）
  2. rr         —— 盈亏比升序
  3. amount     —— 成交额降序（资金容量）
  4. vol_ratio  —— 量比升序（缩量优先）
  5. rand       —— 随机（对照组：如果 rand 和前面差不多，说明排序就是噪音）

用法：python scripts/rank_ability.py --start 20240102 --end 20261027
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

HORIZON = 20      # 未来 20 个交易日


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
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r
    rx, ry = rank(xs), rank(ys)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = (sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry)) ** 0.5
    return num / den if den else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认取本地行情缓存首日")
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
    print(f"计划 {sum(len(v) for v in plan.values())} 条 / {len(plan)} 天")

    rng = random.Random(42)
    # ★ plan order 只有 code/theme/buy_low/buy_high/stop/tp/atr/entry_mid，
    #   没有涨跌幅/成交额/均线距离 ⇒ 从 hist（o/h/l/c/amt/pc）现算特征。
    #   （初版直接读 risk_pct 全为 0，三个键结果一模一样，属假测试）

    def _stop_dist(o):
        bh = float(o.get("buy_high") or 0)
        st = float(o.get("stop") or 0)
        return (bh - st) / bh if bh > 0 else 9.9

    KEYS_SORT = {
        "stop_dist":   lambda o: _stop_dist(o),        # 系统定稿：止损距离升序
        "pct_asc":     lambda o: float(o.get("f_pct") or 0),        # 当日涨幅最低优先（更极端低吸）
        "pct_desc":    lambda o: -float(o.get("f_pct") or 0),       # 涨幅最高优先（追强势）
        "ma20_asc":    lambda o: abs(float(o.get("f_ma20") or 0)),  # 距 MA20 最近
        "ma20_low":    lambda o: float(o.get("f_ma20") or 0),       # 低于 MA20 最多（超跌）
        "amt_desc":    lambda o: -float(o.get("f_amt") or 0),       # 成交额最大（容量）
        "amt_asc":     lambda o: float(o.get("f_amt") or 0),        # 成交额最小（小票弹性）
        "vol_asc":     lambda o: float(o.get("f_vr") or 9.9),       # 缩量优先
        "vol_desc":    lambda o: -float(o.get("f_vr") or 0),        # 放量优先
        "high20_low":  lambda o: float(o.get("f_hi20") or 0),       # 距 20 日高点最远（最超跌）
        "atr_low":     lambda o: float(o.get("f_atr") or 9.9),      # 低波动优先
    }

    results: dict[str, dict] = {}
    _all = list(KEYS_SORT) + ["rand"]
    for name in _all:
        results[name] = {"ics": [], "by_rank": {}}

    for k, orders in plan.items():
        if not isinstance(k, int) or len(orders) < 3:
            continue
        d = days[k] if 0 <= k < len(days) else None
        j = k + HORIZON
        if not d or j >= len(days):
            continue
        # 每只票的未来收益（用买区上沿买入 → T+20 收盘）
        rows = []
        for od in orders:
            bar = (mkt.get(d) or {}).get(od["code"])
            bh = float(od.get("buy_high") or 0)
            if not bar or bh <= 0:
                continue
            b2 = (mkt.get(days[j]) or {}).get(od["code"])
            if not b2 or not b2.get("close"):
                continue
            hh = hist.get(od["code"])
            f: dict = {}
            if hh:
                pp = bisect.bisect_left(hh["idx"], k)
                if 0 <= pp < len(hh["idx"]):
                    cl = hh["c"]; am = hh["amt"]; pcv = hh["pc"]; hi = hh["h"]
                    if pp >= 20:
                        m20 = sum(cl[pp - 19:pp + 1]) / 20
                        f["f_ma20"] = (cl[pp] / m20 - 1) * 100 if m20 else 0.0
                        f["f_hi20"] = (cl[pp] / max(hi[pp - 19:pp + 1]) - 1) * 100 if max(hi[pp - 19:pp + 1]) else 0.0
                    if pp >= 5:
                        a5 = sum(am[pp - 5:pp]) / 5
                        f["f_vr"] = (am[pp] / a5) if a5 else 1.0
                    f["f_pct"] = float(pcv[pp] or 0)
                    f["f_amt"] = float(am[pp] or 0)
                    f["f_atr"] = float(od.get("atr") or 0) / float(od.get("entry_mid") or 1) * 100
            rows.append({**od, "fwd": float(b2["close"]) / bh - 1, **f})
        if len(rows) < 3:
            continue

        for name, fn in list(KEYS_SORT.items()) + [("rand", None)]:
            ordered = sorted(rows, key=(fn if fn else (lambda o: rng.random())))
            fwds = [r["fwd"] for r in ordered]
            rks = list(range(1, len(ordered) + 1))
            ic = _spearman(rks, fwds)
            if ic is not None:
                results[name]["ics"].append(ic)
            for rk, f in zip(rks, fwds):
                b = min(rk, 4)                     # 名次 4 及以上并为一组
                results[name]["by_rank"].setdefault(b, []).append(f)

    print(f"\n{'排序键':12s}{'日度IC均值':>10s}{'IC<0 占比':>10s}{'样本日':>7s}")
    print("-" * 42)
    for name in _all:
        ics = results[name]["ics"]
        if not ics:
            continue
        mean_ic = statistics.fmean(ics)
        neg = sum(1 for x in ics if x < 0) / len(ics) * 100
        print(f"{name:12s}{mean_ic:>+10.3f}{neg:>9.1f}%{len(ics):>7d}")

    print(f"\n{'排序键':12s}" + "".join(f"{'第'+str(i)+'名':>12s}" for i in (1, 2, 3, 4)) + f"{'1-4差值':>10s}")
    print("-" * 68)
    for name in _all:
        br = results[name]["by_rank"]
        if not br:
            continue
        cells, means = [], {}
        for i in (1, 2, 3, 4):
            v = br.get(i) or []
            m = statistics.fmean(v) * 100 if v else float("nan")
            means[i] = m
            cells.append(f"{m:>+10.2f}%({len(v)})")
        delta = means[1] - means[4]
        print(f"{name:12s}" + "".join(cells) + f"{delta:>+9.2f}pp")
    return 0


if __name__ == "__main__":
    sys.exit(main())

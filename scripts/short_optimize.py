# -*- coding: utf-8 -*-
"""短打优化实验：题材强度/新鲜度/个股短线形态 + 出场规则（开盘价买入）。

只评估、不改生产。所有特征均来自信号日 T 及以前；买入在 T+1 开盘。
报告 per-trade（扣双边成本）与真实并发净值，避免重叠仓位虚增累计。
"""
from __future__ import annotations

import argparse
import bisect
import statistics
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B   # noqa: E402
from config import fees                                        # noqa: E402
from quant.backtest.short_horizon import ShortConfig, simulate  # noqa: E402


def _pctrank(vals: list[float]) -> list[float]:
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    r = [0.0] * n
    for pos, i in enumerate(order):
        r[i] = pos / (n - 1) if n > 1 else 0.5
    return r


def _c_all3(rows: list[dict]) -> list[dict]:
    feats = [
        [abs(float(r.get("ma20") or 99.0)) for r in rows],
        [-float(r.get("amt") or 0) for r in rows],
        [-float(r.get("vr") or 0.0) for r in rows],
    ]
    rks = [_pctrank(f) for f in feats]
    idx = sorted(range(len(rows)),
                 key=lambda i: (sum(rk[i] for rk in rks) / 3, rows[i]["code"]))
    return [rows[i] for i in idx]


def _one_word(bar: dict, direction: int) -> bool:
    pc = float(bar.get("pre_close") or 0)
    op, hi, lo = (float(bar.get(k) or 0) for k in ("open", "high", "low"))
    if pc <= 0 or not (op == hi == lo):
        return False
    pct = (op / pc - 1) * 100
    return pct >= 9.5 if direction > 0 else pct <= -9.5


def _metrics(rets: list[float]) -> dict:
    if not rets:
        return {"n": 0}
    wins = [x for x in rets if x > 0]
    losses = [x for x in rets if x <= 0]
    payoff = (statistics.fmean(wins) / abs(statistics.fmean(losses))) if wins and losses else 0.0
    mean = statistics.fmean(rets)
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0.0
    t = mean / (sd / len(rets) ** 0.5) if sd else 0.0
    return {"n": len(rets), "wr": len(wins) / len(rets) * 100,
            "mean": mean * 100, "median": statistics.median(rets) * 100,
            "payoff": payoff, "t": t}


def _net_ret(entry: float, exit_: float, code: str, notional: float) -> float | None:
    """整手 + 真实费率后的单笔收益；买不起 1 手返回 None。"""
    shares = int(notional / entry / 100) * 100
    if shares <= 0:
        return None
    paid = fees.buy_cash(shares * entry, code)
    got = fees.sell_cash(shares * exit_, code)
    return got / paid - 1


def _rank_sort(rows: list[dict], feats: list[list[float]]) -> list[dict]:
    rks = [_pctrank(f) for f in feats]
    score = [sum(rk[i] for rk in rks) / len(rks) for i in range(len(rows))]
    idx = sorted(range(len(rows)), key=lambda i: (score[i], rows[i]["code"]))
    return [rows[i] for i in idx]


def _sorted_variant(rows: list[dict], variant: str) -> list[dict]:
    def vals(key: str, default: float = 0.0, neg: bool = False) -> list[float]:
        return [(-1 if neg else 1) * float(r.get(key) or default) for r in rows]
    ma = [abs(float(r.get("ma20") or 99.0)) for r in rows]
    amt = vals("amt", neg=True)
    vr = vals("vr", neg=True)
    if variant == "c_all3":
        return _rank_sort(rows, [ma, amt, vr])
    if variant == "+heat":
        return _rank_sort(rows, [ma, amt, vr, vals("heat", neg=True)])
    if variant == "+fresh":
        return _rank_sort(rows, [ma, amt, vr, vals("streak")])
    if variant == "+close_pos":
        return _rank_sort(rows, [ma, amt, vr, vals("close_pos", neg=True)])
    if variant == "+mom3":
        return _rank_sort(rows, [ma, amt, vr, vals("mom3", neg=True)])
    if variant == "-mom3":
        return _rank_sort(rows, [ma, amt, vr, vals("mom3")])
    if variant == "+ret5":
        return _rank_sort(rows, [ma, amt, vr, vals("ret5", neg=True)])
    return _c_all3(rows)


def _trade_path(days: list[str], mkt: dict, entry_i: int, code: str,
                max_hold: int, stop: float | None, take: float | None) -> tuple[int, float] | None:
    """逐日按 high/low 判定止盈止损；同日双触发保守按止损先。返回退出下标与价格。"""
    entry = float(((mkt.get(days[entry_i]) or {}).get(code) or {}).get("open") or 0)
    if entry <= 0:
        return None
    sl = entry * (1 + stop) if stop is not None else None
    tp = entry * (1 + take) if take is not None else None
    for j in range(entry_i, min(entry_i + max_hold + 11, len(days))):
        b = (mkt.get(days[j]) or {}).get(code)
        if not b:
            continue
        op, hi, lo, cl = (float(b.get(k) or 0) for k in ("open", "high", "low", "close"))
        if sl is not None and lo <= sl and not _one_word(b, -1):
            return j, min(op, sl) if op < sl else sl       # 跳空低开按开盘，不能幻想止损价成交
        if tp is not None and hi >= tp:
            return j, max(op, tp) if op > tp else tp
        if j >= entry_i + max_hold and not _one_word(b, -1):
            return j, cl
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--per-theme", type=int, default=1,
                    help="研究用候选池宽度；生产保持 1，放宽只用于对照")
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
    plan = B.build_plans(days, mkt, lims, th, hist, a.per_theme, 3,
                         tp_mult=6.0, stop_mult=12.0, selector_mode="small")

    # 题材在计划里连续出现的天数（仅用历史计划，不看未来）
    streak_tbl: dict[str, int] = {}
    per_day: dict[int, list[dict]] = {}
    prev_themes: set[str] = set()
    for k in sorted(x for x in plan if isinstance(x, int)):
        if k + 1 >= len(days):
            continue
        orders = plan[k]
        themes_today = {od["theme"] for od in orders}
        for t in themes_today:
            # 只有昨天也启动才算连续；缺席一天后重新计为首次，不能只在首次出现时永久递增。
            streak_tbl[t] = streak_tbl.get(t, 0) + 1 if t in prev_themes else 1
        prev_themes = themes_today
        rows = []
        for od in orders:
            # 排序只读 T 日及以前。T+1 的 open 仅供旧版逐笔对照，
            # **不得用 T+1 的 amount/high/low/close 过滤或排序**，那是收盘后才知道的。
            # 开盘涨跌停、停牌与费用统一交给下方 short_horizon.simulate 判定。
            b1 = (mkt.get(days[k + 1]) or {}).get(od["code"])
            op = float((b1 or {}).get("open") or 0)
            hh = hist.get(od["code"]); f = {}
            if hh:
                p = bisect.bisect_left(hh["idx"], k)
                if 0 <= p < len(hh["idx"]):
                    cl, am, hi, lo = hh["c"], hh["amt"], hh["h"], hh["l"]
                    if p >= 20:
                        m20 = sum(cl[p - 19:p + 1]) / 20
                        f["ma20"] = abs(cl[p] / m20 - 1) * 100 if m20 else 99.0
                    if p >= 5:
                        a5 = sum(am[p - 5:p]) / 5
                        f["vr"] = am[p] / a5 if a5 else 1.0
                        f["ret5"] = (cl[p] / cl[p - 5] - 1) * 100 if cl[p - 5] else 0.0
                    if p >= 3:
                        f["mom3"] = (cl[p] / cl[p - 3] - 1) * 100 if cl[p - 3] else 0.0
                    span = hi[p] - lo[p]
                    f["close_pos"] = (cl[p] - lo[p]) / span if span > 0 else 0.5
                    f["amt"] = float(am[p] or 0)
            theme = od["theme"]
            f["heat"] = len((lims.get(days[k]) or set()) & th.get(theme, set()))
            f["streak"] = streak_tbl.get(theme, 1)
            rows.append({"code": od["code"], "theme": theme, "open": op, **f})
        if rows:
            per_day[k + 1] = rows

    variants = ["c_all3", "+heat", "+fresh", "+close_pos", "+mom3", "-mom3", "+ret5"]
    print("【排序变体 · 每题材 1 只池，TOP1，持有 3 日，整手+真实费率】")
    print(f"{'变体':14s}{'笔数':>7s}{'胜率':>8s}{'均收益':>9s}{'盈亏比':>8s}{'t值':>7s}")
    for v in variants:
        rets = []
        for i, rows in per_day.items():
            pick = _sorted_variant(rows, v)[0]
            tr = _trade_path(days, mkt, i, pick["code"], 3, None, None)
            if tr and pick["open"] > 0:
                j, px = tr
                ret = _net_ret(pick["open"], px, pick["code"], 1_000_000 / 3)
                if ret is not None:
                    rets.append(ret)
        m = _metrics(rets)
        if m.get("n"):
            print(f"{v:14s}{m['n']:>7d}{m['wr']:>7.1f}%{m['mean']:>+8.2f}%"
                  f"{m['payoff']:>8.2f}{m['t']:>7.2f}")

    print("\n【出场规则 · 同日双触发按止损先】")
    print(f"{'排序/规则':28s}{'笔数':>7s}{'胜率':>8s}{'均收益':>9s}{'盈亏比':>8s}{'t值':>7s}")
    for variant in ("c_all3", "+heat"):
      for label, hold, sl, tp in [
        ("H1 收盘", 1, None, None), ("H2 收盘", 2, None, None), ("H3 收盘", 3, None, None),
        ("H3 + 止损-8%", 3, -0.08, None),
        ("H3 + 止损-8%/止盈5%", 3, -0.08, 0.05),
        ("H3 + 止损-8%/止盈8%", 3, -0.08, 0.08),
        ("H3 + 止损-8%/止盈10%", 3, -0.08, 0.10),
        ("H3 + 止损-5%", 3, -0.05, None),
        ]:
            rets = []
            for i, rows in per_day.items():
                pick = _sorted_variant(rows, variant)[0]
                tr = _trade_path(days, mkt, i, pick["code"], hold, sl, tp)
                if tr and pick["open"] > 0:
                    j, px = tr
                    ret = _net_ret(pick["open"], px, pick["code"], 1_000_000 / hold)
                    if ret is not None:
                        rets.append(ret)
            m = _metrics(rets)
            if m.get("n"):
                print(f"{variant + '/' + label:28s}{m['n']:>7d}{m['wr']:>7.1f}%"
                      f"{m['mean']:>+8.2f}%{m['payoff']:>8.2f}{m['t']:>7.2f}")
    # ---- 最终裁决：复用项目真实短周期撮合（开盘退出、整手、最低佣金、容量）----
    # 这里的信号在 T 日已经排好；simulate 在 T+1 才判断能否买入，
    # 因此不再用 T+1 的全天数据参与任何选股。
    print("\n【真实撮合 short_horizon.simulate · 开盘买入 / h 日后开盘退出】")
    print(f"{'变体':12s}{'持有':>4s}{'笔数':>6s}{'胜率':>8s}{'均笔':>8s}"
          f"{'累计':>9s}{'回撤':>9s}{'涨停拒买':>9s}{'跌停延卖':>9s}")
    for v in ("c_all3", "+heat"):
        for H in (1, 2, 3):
            signals = {}
            for k in sorted(x for x in plan if isinstance(x, int)):
                rows = per_day.get(k + 1)
                if not rows:
                    continue
                pick = _sorted_variant(rows, v)[0]
                bar = (mkt.get(days[k]) or {}).get(pick["code"]) or {}
                signals[k] = [{"code": pick["code"], "theme": pick["theme"],
                               "signal_date": days[k],
                               "amount_yuan": float(bar.get("amount") or 0) * 1000}]
            cfg = ShortConfig(hold_days=H, capital=1_000_000, max_positions=H, per_theme=1)
            out = simulate(days, mkt, signals, cfg)
            rj = out.get("rejects") or {}
            print(f"{v:12s}{H:>4d}{out['n_trades']:>6d}"
                  f"{(out['win_pct'] if out['win_pct'] is not None else 0):>7.1f}%"
                  f"{(out['mean_trade_pct'] if out['mean_trade_pct'] is not None else 0):>+7.2f}%"
                  f"{out['return_pct']:>+8.1f}%{-out['max_drawdown_pct']:>+8.1f}%"
                  f"{rj.get('entry_limit_up', 0):>9d}{rj.get('exit_limit_down', 0):>9d}")
    # ---- 稳健性：按年份 / 资金规模 / 震荡过滤（真实撮合，持有 3 日）----
    def _sim3(variant: str, capital: float = 1_000_000,
              skip_range: bool = False, only_fresh: bool = False,
              start: int = 0, end_i: int | None = None):
        regime = B.TX.market_regime(pro, days) if skip_range else {}
        signals = {}
        for k in sorted(x for x in plan if isinstance(x, int)):
            if skip_range and regime.get(days[k]) == "range":
                continue
            rows = per_day.get(k + 1)
            if only_fresh:
                rows = [r for r in (rows or []) if int(r.get("streak") or 1) == 1]
            if not rows:
                continue
            pick = _sorted_variant(rows, variant)[0]
            bar = (mkt.get(days[k]) or {}).get(pick["code"]) or {}
            signals[k] = [{"code": pick["code"], "theme": pick["theme"],
                           "signal_date": days[k],
                           "amount_yuan": float(bar.get("amount") or 0) * 1000}]
        return simulate(days, mkt, signals,
                        ShortConfig(hold_days=3, capital=capital, max_positions=3),
                        start=start, end=end_i)

    print("\n【稳健性 · 按年份（H3，真实撮合）】")
    for v in ("c_all3", "+heat"):
        cells = []
        for y in sorted({d[:4] for d in days}):
            ids = [i for i, d in enumerate(days) if d.startswith(y)]
            if not ids:
                continue
            out = _sim3(v, start=ids[0], end_i=ids[-1] + 1)
            cells.append(f"{y}: {out['return_pct']:+.1f}%/{out['n_trades']}笔")
        print(f"  {v:10s}" + "；".join(cells))

    print("\n【稳健性 · 资金与震荡过滤（H3，真实撮合）】")
    for cap in (100_000, 1_000_000, 5_000_000):
        out = _sim3("c_all3", capital=cap)
        print(f"  c_all3 本金 {cap/1e4:>6.0f} 万：{out['return_pct']:+.1f}% / "
              f"回撤 {-out['max_drawdown_pct']:.1f}% / {out['n_trades']} 笔")
    for v in ("c_all3", "+heat"):
        for skip in (False, True):
            out = _sim3(v, skip_range=skip)
            print(f"  {v:10s}{'排除range' if skip else '全部环境'}："
                  f"{out['return_pct']:+.1f}% / 回撤 {-out['max_drawdown_pct']:.1f}% / "
                  f"{out['n_trades']} 笔")

    print("\n【题材首次启动过滤 · H3，真实撮合】")
    for fresh in (False, True):
        out = _sim3("c_all3", skip_range=True, only_fresh=fresh)
        print(f"  c_all3 排除range + {'仅首次启动' if fresh else '不限启动天数'}："
              f"{out['return_pct']:+.1f}% / 回撤 {-out['max_drawdown_pct']:.1f}% / "
              f"{out['n_trades']} 笔")
    return 0


if __name__ == "__main__":
    sys.exit(main())

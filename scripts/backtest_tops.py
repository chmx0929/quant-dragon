# -*- coding: utf-8 -*-
"""首选池 / 非首选 / 挂单池∩首选 的对照回测。

背景（2026-11-05 用户提问）
  「只买挂单池和首选池的交集」怎么样？「既然只买首选更差，那买下单池里**排除**首选是否更好？」

为什么不等于线上首选
  线上首选排序第一层是**四条件**（ROE/净利、经营现金流、PE 三年分位、现价在买区）。
  项目没有 PIT 的 PE 历史 ⇒ 本回测用**可得的三条**（ROE+净利>0、经营现金流>0、现价在买区）
  构造 hit3，缺 PE 分位这一条。**排序方向一致、绝对值不可与线上首选等同**。

四个变体（同一份 plan，只做子集筛选，不改选票逻辑）
  V0 全买（基线）
  V1 首选：每日按 (hit3↓, 形态数↓, 距买区上沿↑) 取前 3
  V2 非首选：同一天里**排除** V1 之外的其余挂单
  V3 交集：V1 ∩ 「挂单池口径」（额外要求 止损距离≤30% 且 止盈距离≥10%）

用法
  python scripts/backtest_tops.py --start 20240102 --end 20261027
"""
from __future__ import annotations

import argparse
import bisect
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B   # noqa: E402

FUND = ROOT / "data" / "fund"


def load_pit() -> dict:
    """{code: [(ann_date, roe, ni, ocf), ...]} 按公告日升序（PIT：只用已公告的）。"""
    fina = pickle.loads((FUND / "fina.pkl").read_bytes())
    inc = pickle.loads((FUND / "income.pkl").read_bytes())
    cf = pickle.loads((FUND / "cashflow.pkl").read_bytes())
    rows: dict[str, list] = {}
    for period, df in fina.items():
        inc_df = inc.get(period)
        cf_df = cf.get(period)
        if inc_df is None or cf_df is None:
            continue
        ni = dict(zip(inc_df["ts_code"], inc_df["n_income_attr_p"]))
        ocf = dict(zip(cf_df["ts_code"], cf_df["n_cashflow_act"]))
        for _, r in df.iterrows():
            c = str(r["ts_code"])
            ad = str(r.get("ann_date") or "")
            if not (len(ad) == 8 and ad.isdigit()):
                continue
            try:
                rows.setdefault(c, []).append((ad, float(r.get("roe") or 0),
                                               float(ni.get(c) or 0),
                                               float(ocf.get(c) or 0)))
            except (TypeError, ValueError):
                continue
    for c in rows:
        rows[c].sort()
    return rows


def hit3(pit: dict, code: str, day: str, in_zone: bool) -> int:
    """三条可得条件：ROE>0且净利>0 / 经营现金流>0 / 现价在买区内。"""
    n = 0
    lst = pit.get(code) or []
    if lst:
        i = bisect.bisect_right([x[0] for x in lst], day) - 1
        if i >= 0:
            _ad, roe, ni, ocf = lst[i]
            if roe > 0 and ni > 0:
                n += 1
            if ocf > 0:
                n += 1
    if in_zone:
        n += 1
    return n


def build_variants(days, mkt, hist, plan, pit):
    """返回 {tag: plan_subset}"""
    v = {"V0_full": {}, "V1_top3": {}, "V2_non_top": {}, "V3_isect": {}}
    for k, orders in plan.items():
        if not isinstance(k, int) or not orders:
            continue
        d = days[k] if 0 <= k < len(days) else None
        if not d:
            continue
        scored = []
        for od in orders:
            code = od.get("code")
            h = hist.get(code)
            if not h:
                continue
            p = bisect.bisect_left(h["idx"], k)
            if p >= len(h["idx"]) or h["idx"][p] != k:
                continue
            close = h["c"][p]
            bh = float(od.get("buy_high") or 0)
            gap = abs(close - bh) / bh if bh else 9.0
            inz = bool(od.get("buy_low") and bh and od["buy_low"] <= close <= bh)
            h3 = hit3(pit, code, d, inz)
            ns = 1 if B._is_n_shape(h, p) else 0
            scored.append((h3, ns, gap, od))
        if not scored:
            continue
        scored.sort(key=lambda x: (-x[0], -x[1], x[2], str(x[3].get("code"))))
        top3 = [x[3] for x in scored[:3]]
        rest = [x[3] for x in scored[3:]]
        v["V0_full"][k] = list(orders)
        v["V1_top3"][k] = top3
        v["V2_non_top"][k] = rest
        # V3：首选里再要求 止损≤30% 且 止盈≥10%（挂单池 feasible 口径）
        isect = []
        for od in top3:
            code = od.get("code")
            h = hist.get(code)
            p = bisect.bisect_left(h["idx"], k) if h else -1
            if not h or p < 0 or p >= len(h["idx"]):
                continue
            close = h["c"][p]
            sl, tp = float(od.get("stop") or 0), float(od.get("tp") or 0)
            if close <= 0:
                continue
            if (close - sl) / close <= 0.30 and (tp - close) / close >= 0.10:
                isect.append(od)
        v["V3_isect"][k] = isect
    return v


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None, help="默认取本地行情缓存首日")
    ap.add_argument("--end", default=None, help="默认取最近已完成交易日")
    a = ap.parse_args()
    end, _ = B.resolve_trade_date(a.end)
    if not a.start:
        _ds = sorted(pickle.loads(B.CACHE_DIR.joinpath(
            "marketx_20240102_20261027.pkl").read_bytes()))
        a.start = _ds[0]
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
    pit = load_pit()
    print(f"财务 PIT 覆盖 {len(pit):,} 只 · 挂单计划 {sum(len(v) for v in plan.values())} 条")
    variants = build_variants(days, mkt, hist, plan, pit)
    regime = B.TX.market_regime(pro, days)

    print(f"\n{'变体':12s}{'收益':>9s}{'CAGR':>8s}{'回撤':>8s}{'Calmar':>7s}{'笔数':>5s}{'胜率':>7s}{'单笔均':>8s}")
    print("-" * 62)
    for tag, pl in variants.items():
        cfg = {"source": "B2", "max_pos": 20, "per_theme": 1,
               "allowed_regimes": ("up", "down", "range", "unknown"),
               "max_hold": 120, "init_cash": B.INIT_CASH, "label": tag,
               "entry_at_open": True}
        try:
            r = B.simulate(cfg, days, mkt, hist, pl, regime)
        except Exception as e:  # noqa: BLE001
            print(f"{tag:12s} 失败 {type(e).__name__}: {str(e)[:40]}")
            continue
        cagr = r.get("cagr_pct") or 0
        dd = r.get("max_drawdown_pct") or 1
        print(f"{tag:12s}{(r.get('total_return_pct') or 0):>+8.2f}%{cagr:>+7.2f}%"
              f"{dd:>7.2f}%{cagr/dd:>7.2f}{(r.get('n_trades') or 0):>5d}"
              f"{(r.get('win_rate_pct') or 0):>6.1f}%{(r.get('avg_ret_pct') or 0):>+7.2f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())

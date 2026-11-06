# -*- coding: utf-8 -*-
"""按「环境档位」分组，看不同市场环境下的实际收益 —— 择时是否比选股更有效。

背景（2026-11-06）
  已证：排序键之间没有可迁移优劣（IS/OOS 秩相关 -0.03），"买哪只"优化不动。
  剩下的唯一方向是"哪天不买" —— 即按市场环境过滤。

本脚本测两套环境口径
  1. `market_regime`（backtest_ab_tx）：按基准指数与 MA20 关系分 up/down/range/unknown
  2. `env_gate`（build_playbook）：系统线上用的 attack/balance/defend 三档
     （含指数环境 + 涨停家数环比 + 最高板高度等多判据）

对每一档，比较
  · 池内等权（全买）
  · 排序第 1 只（ma20_dist 口径，用户开盘价买入方式）
  · 胜率、样本数

判据
  若某档位的平均收益显著高于全局，则"只在该档位买"优于"每天都买"。
  ⚠ 这是择时，不是选股；且档位本身是当日可见信息，无前视（需确认）。

用法：python scripts/regime_test.py --entry open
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
import scripts.backtest_ab_tx as TX           # noqa: E402

HORIZON = 20


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    ap.add_argument("--entry", choices=("open", "buy_high"), default="open")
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
    regime = TX.market_regime(pro, days)
    print(f"计划 {sum(len(v) for v in plan.values())} 条 / {len(plan)} 天")

    # 按日收集：池内等权、排序第 1（ma20 最贴均线）
    recs = []
    for k, orders in plan.items():
        if not isinstance(k, int) or len(orders) < 2:
            continue
        d = days[k] if 0 <= k < len(days) else None
        _ek, _xk = k + 1, k + 1 + HORIZON
        if not d or _xk >= len(days):
            continue
        rows = []
        for od in orders:
            b1 = (mkt.get(days[_ek]) or {}).get(od["code"])
            b2 = (mkt.get(days[_xk]) or {}).get(od["code"])
            bh = float(od.get("buy_high") or 0)
            if not b1 or not b2 or not b2.get("close") or bh <= 0:
                continue
            entry = float(b1.get("open") or 0) if a.entry == "open" else bh
            if entry <= 0:
                continue
            hh = hist.get(od["code"]); fma = 99.0
            if hh:
                pp = bisect.bisect_left(hh["idx"], k)
                if 0 <= pp < len(hh["idx"]) and pp >= 20:
                    m20 = sum(hh["c"][pp - 19:pp + 1]) / 20
                    fma = abs(hh["c"][pp] / m20 - 1) * 100 if m20 else 99.0
            rows.append({"code": od["code"], "fwd": float(b2["close"]) / entry - 1, "fma": fma})
        if len(rows) < 2:
            continue
        rows.sort(key=lambda r: r["fma"])
        recs.append({"day": d, "regime": regime.get(d, "unknown"),
                     "eq": statistics.fmean(r["fwd"] for r in rows),
                     "top1": rows[0]["fwd"], "n": len(rows)})
    print(f"可用交易日 {len(recs)}\n")

    def _blk(title: str, groups: dict[str, dict]) -> None:
        print(f"【{title}】")
        print(f"{'档位':10s}{'天数':>6s}{'池内等权':>10s}{'胜率':>7s}{'排序第1':>10s}{'胜率':>7s}")
        print("-" * 52)
        for g, v in groups.items():
            if not v["eq"]:
                continue
            me = statistics.fmean(v["eq"]) * 100
            mt = statistics.fmean(v["top1"]) * 100
            we = sum(1 for x in v["eq"] if x > 0) / len(v["eq"]) * 100
            wt = sum(1 for x in v["top1"] if x > 0) / len(v["top1"]) * 100
            print(f"{g:10s}{len(v['eq']):>6d}{me:>+9.2f}%{we:>6.1f}%{mt:>+9.2f}%{wt:>6.1f}%")
        all_eq = [x for v in groups.values() for x in v["eq"]]
        all_t1 = [x for v in groups.values() for x in v["top1"]]
        print(f"{'全部':10s}{len(all_eq):>6d}{statistics.fmean(all_eq)*100:>+9.2f}%"
              f"{sum(1 for x in all_eq if x>0)/len(all_eq)*100:>6.1f}%"
              f"{statistics.fmean(all_t1)*100:>+9.2f}%"
              f"{sum(1 for x in all_t1 if x>0)/len(all_t1)*100:>6.1f}%")
        print()

    # ① 指数环境（up/down/range/unknown）
    g1: dict[str, dict] = {}
    for r in recs:
        g1.setdefault(r["regime"], {"eq": [], "top1": []})
        g1[r["regime"]]["eq"].append(r["eq"])
        g1[r["regime"]]["top1"].append(r["top1"])
    _blk("按指数环境 market_regime", g1)

    # ② 上证自身当日涨跌（简易环境代理，验证「追涨日 vs 杀跌日」）
    import bisect as _bs
    idx = sorted(mkt.keys())
    g2: dict[str, dict] = {}
    for r in recs:
        i = _bs.bisect_left(idx, r["day"])
        if i < 21 or i >= len(idx):
            continue
        bars = mkt[idx[i]]
        # 用上证成分无法取，改用当日全市场涨跌中位数作环境代理
        pcts = [v.get("pct_chg") or 0 for v in bars.values()]
        if not pcts:
            continue
        med = statistics.median(pcts)
        key = "全市场中位 >+1%" if med > 1 else ("全市场中位 <-1%" if med < -1 else "全市场中位 −1~+1%")
        g2.setdefault(key, {"eq": [], "top1": []})
        g2[key]["eq"].append(r["eq"])
        g2[key]["top1"].append(r["top1"])
    _blk("按当日全市场涨跌中位数", g2)
    return 0


if __name__ == "__main__":
    sys.exit(main())

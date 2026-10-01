#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 组合层动态仓位回测（P2-6）—— 把「固定仓位上限」改为「随市场状态动态调整」。

问题（README 自陈的已知局限）
------------------------------
> 「收益只能来自仓位管理与择时，**而这层目前完全缺失**」

现状：主路径 = `max_pos=10` **固定不变**，不管市场是 up / range / down。
`build_playbook.ENV_POLICY` 虽然是「进攻20 / 中性14 / 防守10」，但那是**规则政策**，
**从未在回测里验证过是否有正增量**（纪律 8：任何风控改动都要先证明正增量）。

方法
----
复用 `optimize_main_path` 的同一份 plan 与 `PP.simulate`，只改 `max_pos`：
  - 基线：全期固定 10
  - 方案A「状态映射」：up→20 / range→10 / down→5
  - 方案B「状态映射（温和）」：up→15 / range→10 / down→5
  - 方案C「二值」：up→20 / else→5
  - 方案D「反向（对照）」：up→5 / range→10 / down→20

⚠️ 实现方式：`PP.simulate` 的 `max_pos` 是**常量**，要动态就必须按日改。
   这里不改 simulate（避免污染主回测），而是**按 regime 分段跑**再把净值拼接 ——
   但分段拼接会在边界处产生不连续（持仓跨段）。
   ⇒ 因此采用更诚实的做法：**直接给 simulate 传一个 dict 型 max_pos**（按日取值），
     并明确标注这是对 `PP.simulate` 的一处**只读扩展**（不改变其原有行为）。

输出： data/backtest/dyn_pos_<date>.json
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_orderflow as OF  # noqa: E402
import scripts.backtest_plan_portfolio as PP  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from config.settings import DATA_DIR, latest_trade_date  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"


def _load(start: str, end: str, max_themes: int = 40, news_dir: str | None = None):
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, max_themes)
    regime = TX.market_regime(pro, days)
    if news_dir:
        import scripts.backtest_news_driven as ND  # noqa: E402
        pol = ND._load_policy_themes_by_day(days, news_dir)
        allp = set().union(*pol.values()) if pol else set()
        for k, v in ND._resolve_policy_members(pro, allp).items():
            th_members.setdefault(k, v)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    return days, mkt, lims, hist, th_members, regime


def _simulate_dyn(cfg: dict, days, mkt, hist, plan, regime) -> dict:
    """与 `PP.simulate` **逐行等价**，唯一差异：`max_pos` 允许是
    `dict[date, int]`（按日取值）或 int（常量）。"""

    def _cap(d: str) -> int:
        mp = cfg["max_pos"]
        return int(mp.get(d, 0)) if isinstance(mp, dict) else int(mp)

    cash = cfg["init_cash"]
    positions: list[dict] = []
    pending: list[dict] = []
    held: set[str] = set()
    equity_curve: list[float] = []
    trades: list[dict] = []
    from collections import defaultdict
    rej = defaultdict(int)

    for k, d in enumerate(days):
        q = mkt.get(d, {})
        cap = _cap(d)

        still: list[dict] = []
        for pos in positions:
            row = q.get(pos["code"])
            if not row or k <= pos["entry_idx"]:
                still.append(pos); continue
            o, hh, ll, cl = row["open"], row["high"], row["low"], row["close"]
            px, reason = None, ""
            if pos["stop"] and o <= pos["stop"]:
                px, reason = o, "stop_gap"
            elif o >= pos["tp"]:
                px, reason = o, "tp_gap"
            elif pos["stop"] and ll <= pos["stop"]:
                px, reason = pos["stop"], "stop"
            elif hh >= pos["tp"]:
                px, reason = pos["tp"], "tp"
            elif k >= pos["exit_idx"]:
                if TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                    pos["exit_idx"] = k + 1
                    still.append(pos); continue
                px, reason = cl, "timeout_close"
            if px is None or px <= 0:
                still.append(pos); continue
            gross = pos["shares"] * px
            cash += PP.F.sell_cash(gross, pos["code"])
            trades.append({"code": pos["code"], "theme": pos["theme"],
                           "ret": PP.F.sell_cash(gross, pos["code"]) / pos["cost"] - 1,
                           "reason": reason, "hold": k - pos["entry_idx"]})
            held.discard(pos["code"])
        positions = still

        still_p: list[dict] = []
        for od in pending:
            if k > od["expire_idx"]:
                rej["order_expired"] += 1; continue
            row = q.get(od["code"])
            if not row:
                still_p.append(od); continue
            if od["code"] in held:
                rej["already_held"] += 1; continue
            if len(positions) >= cap:
                still_p.append(od); continue
            if (row.get("amount") or 0) < TX.MIN_AMOUNT:
                still_p.append(od); continue
            if TX._is_one_word(row) and (row.get("pct_chg") or 0) > 0:
                still_p.append(od); continue
            if row["low"] > od["buy_high"]:
                still_p.append(od); continue
            fill = min(row["open"], od["buy_high"]) if row["open"] > 0 else od["buy_high"]
            theme_n = sum(1 for p in positions if p["theme"] == od["theme"])
            if theme_n >= cfg["per_theme"]:
                rej["theme_full"] += 1; continue
            cur_equity = cash + sum(p["shares"] * (q.get(p["code"], {}).get("close")
                                                   or p["entry_px"]) for p in positions)
            alloc = min(cash, cur_equity / cap) if (cur_equity > 0 and cap > 0) else 0.0
            import math
            shares = math.floor(alloc / (fill * (1 + PP.BUY_FEE)) / 100) * 100
            if shares <= 0:
                rej["no_cash"] += 1; continue
            cost = PP.F.buy_cash(shares * fill, od["code"])
            if cost > cash:
                shares = math.floor(cash / (fill * (1 + PP.BUY_FEE)) / 100) * 100
                cost = PP.F.buy_cash(shares * fill, od["code"]) if shares > 0 else 0.0
            if shares <= 0:
                rej["no_cash"] += 1; continue
            cash -= cost
            held.add(od["code"])
            positions.append({"code": od["code"], "theme": od["theme"],
                              "shares": shares, "cost": cost, "entry_px": fill,
                              "entry_idx": k, "stop": od["stop"], "tp": od["tp"],
                              "exit_idx": k + cfg["max_hold"]})
        pending = still_p

        equity = cash + sum(p["shares"] * (q.get(p["code"], {}).get("close")
                                           or p["entry_px"]) for p in positions)
        equity_curve.append(equity)

        if regime.get(d, "unknown") not in cfg["allowed_regimes"]:
            continue
        nxt = k + 1
        if nxt >= len(days):
            continue
        for od in plan.get(k, []):
            if od["code"] in held or any(x["code"] == od["code"] for x in pending):
                continue
            pending.append({**od, "expire_idx": nxt + PP.ORDER_TTL - 1})

    final = equity_curve[-1] if equity_curve else cfg["init_cash"]
    rets = [t["ret"] * 100 for t in trades]
    geo = 1.0
    for x in rets:
        geo *= (1 + x / 100)
    geo = (geo ** (1 / len(rets)) - 1) * 100 if rets and geo > 0 else 0.0
    peak, mdd = cfg["init_cash"], 0.0
    for e in equity_curve:
        peak = max(peak, e)
        mdd = max(mdd, (peak - e) / peak * 100 if peak else 0)
    yrs = len(days) / 244.0
    import statistics
    win = sum(1 for x in rets if x > 0) / len(rets) * 100 if rets else 0.0
    return {
        "final_equity": round(final, 2),
        "total_return_pct": round((final / cfg["init_cash"] - 1) * 100, 2),
        "cagr_pct": round(((final / cfg["init_cash"]) ** (1 / yrs) - 1) * 100, 2) if yrs > 0 and final > 0 else -100.0,
        "max_drawdown_pct": round(mdd, 2),
        "trade_win_pct": round(win, 1),
        "n_trades": len(trades),
        "trade_mean_pct": round(statistics.mean(rets), 3) if rets else 0.0,
        "hold_mean_days": round(statistics.mean([t["hold"] for t in trades]), 1) if trades else 0.0,
        "equity_curve": [round(x, 2) for x in equity_curve],
    }


SCHEMES = {
    "基线·固定10":         lambda rg: 10,
    "A·状态映射(20/10/5)":  lambda rg: {"up": 20, "range": 10, "down": 5}.get(rg, 10),
    "B·温和(15/10/5)":      lambda rg: {"up": 15, "range": 10, "down": 5}.get(rg, 10),
    "C·二值(20/5)":         lambda rg: {"up": 20}.get(rg, 5),
    "D·反向(5/10/20)":      lambda rg: {"up": 5, "range": 10, "down": 20}.get(rg, 10),
}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="不传则取最近一个已完成交易日")
    ap.add_argument("--news-dir", default="data/news/backfill")
    ap.add_argument("--geom", default="6.0,6.0,120")
    ap.add_argument("--pool", type=int, default=1)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    # ★ 不硬编码回测终点（纪律 13）
    args.end = args.end or latest_trade_date()
    if not args.end:
        print("[dyn] 无法确定交易日，请显式传 --end", file=sys.stderr)
        return 1

    tp, stop, mh = [float(x) if x != "None" else None for x in args.geom.split(",")]
    mh = int(mh)

    days, mkt, lims, hist, th_members, regime = _load(
        args.start, args.end, news_dir=args.news_dir)
    print(f"[dyn] {len(days)} 交易日；regime 分布 "
          f"{ {k: sum(1 for v in regime.values() if v == k) for k in set(regime.values())} }",
          file=sys.stderr)

    plan = PP.build_plans(days, mkt, lims, th_members, hist, args.pool, 3,
                          tp_mult=tp, stop_mult=stop, use_cache=True)

    results = []
    for name, fn in SCHEMES.items():
        mp = {d: fn(regime.get(d, "unknown")) for d in days}
        cfg = {"source": "B2", "max_pos": mp, "per_theme": 1,
               "allowed_regimes": ("up", "down", "range", "unknown"),
               "max_hold": mh, "init_cash": PP.INIT_CASH, "label": name}
        r = _simulate_dyn(cfg, days, mkt, hist, plan, regime)
        r["scheme"] = name
        r["equiv_fixed"] = sorted(set(mp.values()))
        results.append(r)
        print(f"[dyn] {name:22s} 收益 {r['total_return_pct']:+8.2f}%  "
              f"回撤 {r['max_drawdown_pct']:6.2f}%  胜率 {r['trade_win_pct']:5.1f}%  "
              f"{r['n_trades']:4d} 笔", file=sys.stderr)

    base = results[0]
    for r in results:
        r["delta_vs_base_pp"] = round(r["total_return_pct"] - base["total_return_pct"], 2)

    out = {
        "mode": "dynamic_position",
        "window": {"start": args.start, "end": args.end, "days": len(days)},
        "config": {"geom": f"tp{tp:g}/stop{stop:g}·{mh}日", "plan_per_theme": args.pool,
                   "news_dir": args.news_dir},
        "regime_days": {k: sum(1 for v in regime.values() if v == k)
                        for k in sorted(set(regime.values()))},
        "results": results,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "limitations": [
            "动态仓位=按 regime 逐日改变 max_pos；本脚本是 PP.simulate 的逐行等价重写，只扩展了 max_pos 接受 dict",
            "regime 用上证 vs MA20（含斜率），是当日可得数据，无未来函数",
            "成分股前视偏差仍在 ⇒ 只读配置间相对结论",
            "「收益变高」不等于「策略变好」—— 需同时看回撤与是否单调",
        ],
    }
    p = Path(args.out) if args.out else RESULT_DIR / f"dyn_pos_{datetime.now():%Y%m%d}.json"
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[dyn] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

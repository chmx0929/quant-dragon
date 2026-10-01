#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 止损压力测试 —— 算持有期内「最大不利偏移」(MAE) 分布，判断 6×ATR 止损是否形同虚设。

背景（2026-10-01）
------------------
同源主路径回测里 `tp6/stop无` 与 `tp6/stop6` 结果**逐位一致** ⇒ 6×ATR 止损
在 666 个交易日里**一次都没触发**。这不能直接读作「止损有效」，必须回答：

  6×ATR 到底落在持仓浮亏分布的第几分位？如果它在 99% 分位之外，
  那它不是「保护」，只是「从未被测试的假设」。

方法
----
复用 `backtest_plan_portfolio.simulate` 的**同一套**挂单/成交/离场规则，
但把每笔已成交持仓的**逐日最低价**记下来，算：
  - MAE_before_exit = min(low) / entry_px - 1        （实际离场前的最深浮亏）
  - mae_atr         = MAE_before_exit / (stop_dist/6)（以 ATR 为单位, 便于对照 6×ATR）

然后输出分位数 + 「若止损设为 k×ATR，会有多少笔被提前止损」的敏感度表。

输出： data/backtest/stop_stress_<date>.json
"""
from __future__ import annotations

import json
import statistics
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
from quant.screen.levels import EXIT_MODE, MAX_HOLD_DAYS  # noqa: E402

INIT_CASH = PP.INIT_CASH

RESULT_DIR = DATA_DIR / "backtest"


def _pct(xs: list[float], q: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    i = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[i]


def load_all(start: str, end: str, max_themes: int = 40, news_dir: str | None = None):
    """与 optimize_main_path 同源的数据加载（保证口径一致，纪律 11）。"""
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
        pol_by_day = ND._load_policy_themes_by_day(days, news_dir)
        all_pol = set().union(*pol_by_day.values()) if pol_by_day else set()
        for k, v in ND._resolve_policy_members(pro, all_pol).items():
            th_members.setdefault(k, v)

    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    return days, mkt, lims, hist, th_members, regime


def run(start: str, end: str, per_theme: int = 1, tp_mult: float = 6.0,
        stop_mult: float = 6.0, max_hold: int = 120,
        news_dir: str | None = "data/news/backfill") -> dict:
    days, mkt, lims, hist, th_members, regime = load_all(start, end, news_dir=news_dir)
    print(f"[stress] 交易日 {len(days)} 天（{days[0]} ~ {days[-1]}）", file=sys.stderr)

    cfg = {"source": "B2", "max_pos": 10, "per_theme": 1,
           "allowed_regimes": ("up", "down", "range", "unknown"),
           "max_hold": max_hold, "init_cash": INIT_CASH,
           "label": f"tp{tp_mult:g}/stop{stop_mult:g}·{max_hold}日"}
    plan = PP.build_plans(days, mkt, lims, th_members, hist, per_theme,
                          min_limit=3, tp_mult=tp_mult, stop_mult=stop_mult,
                          use_cache=True)
    base = PP.simulate(cfg, days, mkt, hist, plan, regime)

    # ★ 重放一遍，但记录每笔持仓的逐日最低价（MAE）
    mae_rows = _replay_mae(cfg, days, mkt, hist, plan, regime)

    mae = [r["mae_pct"] for r in mae_rows]
    mae_atr = [r["mae_atr"] for r in mae_rows if r["mae_atr"] is not None]

    out = {
        "mode": "stop_stress",
        "window": {"start": start, "end": end, "days": len(days)},
        "config": {"geom": f"tp{tp_mult}/stop{stop_mult}·{max_hold}日",
                   "plan_per_theme": per_theme, "max_pos": cfg["max_pos"]},
        "n_trades": len(mae_rows),
        "stop_ever_triggered": sum(1 for r in mae_rows if r["reason"] in ("stop", "stop_gap")),
        "mae_pct": {
            "mean": round(statistics.mean(mae), 2) if mae else None,
            "median": round(statistics.median(mae), 2) if mae else None,
            "p05": _pct(mae, 0.05), "p10": _pct(mae, 0.10),
            "p25": _pct(mae, 0.25), "p50": _pct(mae, 0.50),
            "min": min(mae) if mae else None,
        },
        "mae_in_atr_units": {
            "note": "1.0 = 1×ATR。当前线上止损 = 6×ATR",
            "median": round(statistics.median(mae_atr), 2) if mae_atr else None,
            "p90": _pct(mae_atr, 0.90), "p95": _pct(mae_atr, 0.95),
            "max": max(mae_atr) if mae_atr else None,
        },
        "stop_mult_sensitivity": _sensitivity(mae_atr, mae_rows),
        "samples": sorted(mae_rows, key=lambda r: r["mae_pct"])[:10],
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "bench_total_return_pct": base["total_return_pct"],
        "bench_win_pct": base["trade_win_pct"],
        "limitations": [
            "只统计**已成交**的持仓；未成交的挂单不进入样本（不影响 MAE 结论方向）",
            "MAE 用日线 low 计算，日内更深但收盘拉回的情况无法捕捉",
            "成分股前视偏差仍在 ⇒ 绝对数值不可信，只看分位与敏感度",
            "止损敏感度表是**事后统计**，不是「改成 k×ATR 的收益」——因果需另跑回测",
        ],
    }
    return out


def _replay_mae(cfg, days, mkt, hist, plan, regime) -> list[dict]:
    """与 simulate 同一套规则重放，额外记录每笔持仓离场前的最低价。"""
    cash = cfg["init_cash"]
    positions: list[dict] = []
    pending: list[dict] = []
    held: set[str] = set()
    rows: list[dict] = []

    for k, d in enumerate(days):
        q = mkt.get(d, {})

        # 逐日更新持仓的最低浮亏
        for pos in positions:
            row = q.get(pos["code"])
            if not row or k <= pos["entry_idx"]:
                continue
            lo = row["low"]
            if lo > 0:
                m = lo / pos["entry_px"] - 1
                pos["mae"] = min(pos.get("mae", 0.0), m)

        # 离场（与 simulate 逐条一致）
        still: list[dict] = []
        for pos in positions:
            row = q.get(pos["code"])
            if not row:
                still.append(pos); continue
            if k <= pos["entry_idx"]:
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
                if PP.TX._is_one_word(row) and (row.get("pct_chg") or 0) < 0:
                    pos["exit_idx"] = k + 1
                    still.append(pos); continue
                px, reason = cl, "timeout_close"
            if px is None or px <= 0:
                still.append(pos); continue
            gross = pos["shares"] * px
            cash += PP.F.sell_cash(gross, pos["code"])
            mae = pos.get("mae", 0.0)
            stop_dist = pos.get("stop_dist") or 0.0
            atr = pos.get("atr") or 0.0
            rows.append({
                "code": pos["code"], "theme": pos["theme"],
                "reason": reason, "hold": k - pos["entry_idx"],
                "ret_pct": round((PP.F.sell_cash(gross, pos["code"]) / pos["cost"] - 1) * 100, 2),
                "mae_pct": round(mae * 100, 2),
                "stop_dist_pct": round(stop_dist / pos["entry_px"] * 100, 2) if pos["entry_px"] else None,
                # MAE 以 ATR 为单位；止损距离 = stop_mult×ATR ⇒ 除以 (stop_dist/stop_mult)
                "mae_atr": round(abs(mae) * pos["entry_px"] / atr, 2) if atr > 0 else None,
            })
            held.discard(pos["code"])
        positions = still

        # 挂单成交
        still_p: list[dict] = []
        for od in pending:
            if k > od["expire_idx"]:
                continue
            row = q.get(od["code"])
            if not row:
                still_p.append(od); continue
            if od["code"] in held:
                continue
            if len(positions) >= cfg["max_pos"]:
                still_p.append(od); continue
            if (row.get("amount") or 0) < PP.TX.MIN_AMOUNT:
                still_p.append(od); continue
            if PP.TX._is_one_word(row) and (row.get("pct_chg") or 0) > 0:
                still_p.append(od); continue
            if row["low"] > od["buy_high"]:
                still_p.append(od); continue
            fill = min(row["open"], od["buy_high"]) if row["open"] > 0 else od["buy_high"]
            if fill <= 0:
                still_p.append(od); continue
            # 与 simulate 一致：等权，单笔 = 当前净值 / max_pos（这里用 init_cash 近似）
            alloc = min(cash, cfg["init_cash"] / cfg["max_pos"])
            shares = int(alloc / fill / 100) * 100
            if shares <= 0:
                still_p.append(od); continue
            cost = PP.F.buy_cash(shares * fill, od["code"])
            if cost > cash:
                still_p.append(od); continue
            cash -= cost
            atr = od.get("atr") or 0.0
            entry_px = fill
            stop = od["stop"]
            positions.append({
                "code": od["code"], "theme": od["theme"], "shares": shares,
                "cost": cost, "entry_px": entry_px, "entry_idx": k,
                "stop": stop, "tp": od["tp"], "exit_idx": k + cfg["max_hold"],
                "atr": atr,
                "stop_dist": (entry_px - stop) if stop and stop < entry_px else 0.0,
                "mae": 0.0, "order": od,
            })
            held.add(od["code"])
        pending = still_p

        # 下新单（执行前一日信号）—— 与 simulate 第 4 步一致
        if regime.get(d, "unknown") not in cfg["allowed_regimes"]:
            continue
        nxt = k + 1
        if nxt >= len(days):
            continue
        for od in plan.get(k, []):
            if od["code"] in held or any(x["code"] == od["code"] for x in pending):
                continue
            pending.append({**od, "expire_idx": nxt + PP.ORDER_TTL - 1})

    return rows


def _sensitivity(mae_atr: list[float], rows: list[dict]) -> list[dict]:
    """若止损改成 k×ATR，会有多少笔被提前触发（事后统计，非收益）。"""
    total = len(rows)
    out: list[dict] = []
    for k in (2.0, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0):
        hit = sum(1 for a in mae_atr if a >= k)
        out.append({
            "stop_mult": k,
            "would_trigger": hit,
            "trigger_pct": round(hit / total * 100, 1) if total else None,
        })
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None,
                    help="不传则取最近一个已完成交易日")
    ap.add_argument("--per-theme", type=int, default=1)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    # ★ 不硬编码回测终点（纪律 13）：默认取最近一个已完成交易日
    args.end = args.end or latest_trade_date()
    if not args.end:
        print("[stress] 无法确定交易日，请显式传 --end", file=sys.stderr)
        return 1

    out = run(args.start, args.end, per_theme=args.per_theme)
    p = Path(args.out) if args.out else (RESULT_DIR / f"stop_stress_{datetime.now():%Y%m%d}.json")
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[stress] → {p}")
    print(f"  成交 {out['n_trades']} 笔；止损实际触发 {out['stop_ever_triggered']} 次")
    m = out["mae_pct"]
    print(f"  MAE（离场前最深浮亏）: 中位 {m['median']}% / p10 {m['p10']}% / 最小 {m['min']}%")
    a = out["mae_in_atr_units"]
    print(f"  MAE（ATR 单位）: 中位 {a['median']} / p90 {a['p90']} / p95 {a['p95']} / 最大 {a['max']}")
    print("  止损倍率敏感度（事后统计）：")
    for s in out["stop_mult_sensitivity"]:
        print(f"     {s['stop_mult']}×ATR → 会触发 {s['would_trigger']} 笔（{s['trigger_pct']}%）")
    return 0


if __name__ == "__main__":
    sys.exit(main())

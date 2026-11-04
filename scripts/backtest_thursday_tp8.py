#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""专项回测：每周四收盘价买入推荐股 · +8% 止盈 · 持有 5 个交易日到期卖出。

规则（用户 2026-11-04 口径，逐条对应，不增不减）
  1. 建仓日：**每周四**（信号日 = 周四，收盘价成交，不等到次日）
  2. 标的：当日 `build_plans` 产出的推荐（与线上同一套：题材阶段闸门 + 量价 + 风险预算）
  3. 止盈：**+8%**（按成交价算），盘中触及即成交
  4. 到期：持有 **5 个交易日**仍未止盈 ⇒ 按第 5 日收盘价卖出
  5. **不设止损**（用户未提，故不加——只测"止盈 + 时间止损"这一组合）
  6. 仓位：等权，单日最多 max_pos 只；周四建仓、下周四到期 ⇒ 周度批次天然不重叠，
     故可用"每周复利"合成净值。

为什么单独写脚本而不改主回测
  主引擎 `backtest_plan_portfolio.py` 的入场口径只有 zone/open（次日成交），
  且几何是 ATR 倍数。改它会动既有全部结论（177 笔那套）。此处只读它的
  数据装配与 `build_plans`，另起独立模拟器，互不影响。

用法
  python scripts/backtest_thursday_tp8.py --start 20240102 --end 20261027
  python scripts/backtest_thursday_tp8.py --start 20250701 --end 20261027 --tp 0.08 --hold 5
"""
from __future__ import annotations

import argparse
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B          # noqa: E402
from config.settings import resolve_trade_date        # noqa: E402


def build_plan(start: str, end: str, per_theme: int, min_limit: int) -> tuple:
    """复用主回测的数据装配，返回 (days, mkt, plan)。"""
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = B.PF.load_themes_cached(pro, 40)
    hist = B.OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    plan = B.build_plans(days, mkt, lims, th_members, hist, per_theme, min_limit)
    return days, mkt, plan


def simulate(days: list[str], mkt: dict, plan: dict, *, weekday: int = 3,
             tp_pct: float = 0.08, hold: int = 5, max_pos: int = 20) -> dict:
    """按用户规则模拟，返回逐笔与批次统计。"""
    idx = {d: i for i, d in enumerate(days)}
    trades: list[dict] = []
    cohorts: list[dict] = []

    for k, d in enumerate(days):
        try:
            wd = datetime.strptime(d, "%Y%m%d").weekday()
        except ValueError:
            continue
        if wd != weekday:
            continue
        orders = (plan.get(k) or [])[:max_pos]
        seen, picks = set(), []
        for od in orders:
            c = od.get("code")
            if not c or c in seen:
                continue
            bar = (mkt.get(d) or {}).get(c)
            if not bar or not bar.get("close"):
                continue
            seen.add(c)
            picks.append((c, float(bar["close"]), od.get("theme") or ""))
        if not picks:
            continue

        rets = []
        for c, entry, th in picks:
            tp = entry * (1 + tp_pct)
            exit_px, exit_day, reason = None, None, "time"
            for j in range(1, hold + 1):
                kk = k + j
                if kk >= len(days):
                    break
                b2 = (mkt.get(days[kk]) or {}).get(c)
                if not b2:
                    continue
                if b2.get("high") and float(b2["high"]) >= tp:
                    exit_px, exit_day, reason = tp, j, "tp"
                    break
            if exit_px is None:
                # 到期：取第 hold 个交易日的收盘（不足则取最后可用）
                kk = min(k + hold, len(days) - 1)
                for back in range(kk, k, -1):
                    b2 = (mkt.get(days[back]) or {}).get(c)
                    if b2 and b2.get("close"):
                        exit_px, exit_day = float(b2["close"]), back - k
                        break
            if exit_px is None:
                continue
            ret = exit_px / entry - 1
            rets.append(ret)
            trades.append({"date": d, "code": c, "theme": th, "entry": entry,
                           "exit": exit_px, "ret": ret, "days": exit_day, "reason": reason})

        if rets:
            cohorts.append({"date": d, "n": len(rets), "ret": statistics.fmean(rets)})

    if not trades:
        return {"trades": [], "cohorts": [], "n": 0}

    equity, peak, mdd = 1.0, 1.0, 0.0
    for co in cohorts:
        equity *= (1 + co["ret"])
        peak = max(peak, equity)
        mdd = min(mdd, equity / peak - 1)

    rets = [t["ret"] for t in trades]
    wins = [r for r in rets if r > 0]
    loses = [r for r in rets if r <= 0]
    tp_hits = sum(1 for t in trades if t["reason"] == "tp")
    span_days = (datetime.strptime(days[-1], "%Y%m%d")
                 - datetime.strptime(days[0], "%Y%m%d")).days / 365.25
    return {
        "n": len(trades), "cohorts": cohorts,
        "total_return": (equity - 1) * 100,
        "cagr": ((equity ** (1 / span_days) - 1) * 100) if span_days > 0 and equity > 0 else None,
        "max_dd": mdd * 100,
        "win_pct": len(wins) / len(rets) * 100,
        "avg": statistics.fmean(rets) * 100,
        "median": statistics.median(rets) * 100,
        "avg_win": statistics.fmean(wins) * 100 if wins else 0.0,
        "avg_loss": statistics.fmean(loses) * 100 if loses else 0.0,
        "tp_rate": tp_hits / len(trades) * 100,
        "avg_hold": statistics.fmean([t["days"] for t in trades]),
        "best": max(rets) * 100, "worst": min(rets) * 100,
        "weeks": len(cohorts),
        "trades": trades,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20240102")
    ap.add_argument("--end", default=None)
    ap.add_argument("--tp", type=float, default=0.08, help="止盈比例（0.08 = +8%%）")
    ap.add_argument("--hold", type=int, default=5, help="最长持有交易日数")
    ap.add_argument("--weekday", type=int, default=3, help="建仓星期（0=周一 … 3=周四）")
    ap.add_argument("--max-pos", type=int, default=20)
    ap.add_argument("--per-theme", type=int, default=1)
    ap.add_argument("--min-limit", type=int, default=3)
    a = ap.parse_args()

    end, _src = resolve_trade_date(a.end)
    days, mkt, plan = build_plan(a.start, end, a.per_theme, a.min_limit)
    r = simulate(days, mkt, plan, weekday=a.weekday, tp_pct=a.tp,
                 hold=a.hold, max_pos=a.max_pos)
    if not r.get("n"):
        print("[tp8] 无成交（检查窗口/题材数据）", file=sys.stderr)
        return 2

    print(f"[tp8] {days[0]}~{days[-1]} · 每周{'一二三四五六日'[a.weekday]}收盘买入"
          f" · 止盈 {a.tp*100:.0f}% · 最长持有 {a.hold} 日 · 不设止损")
    print(f"  批次 {r['weeks']} 周 | 成交 {r['n']} 笔 | 平均每日 {r['n']/r['weeks']:.1f} 只")
    print(f"  累计 {r['total_return']:+.2f}%  | 年化 {r['cagr']:+.2f}%  | 最大回撤 {r['max_dd']:.2f}%")
    print(f"  胜率 {r['win_pct']:.1f}%  | 止盈命中率 {r['tp_rate']:.1f}%  | 平均持有 {r['avg_hold']:.1f} 日")
    print(f"  单笔均 {r['avg']:+.2f}%  中位 {r['median']:+.2f}%  "
          f"盈均 {r['avg_win']:+.2f}%  亏均 {r['avg_loss']:+.2f}%  "
          f"最好 {r['best']:+.2f}%  最差 {r['worst']:+.2f}%")
    return 0


if __name__ == "__main__":
    sys.exit(main())

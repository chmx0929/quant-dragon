#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 执行现实性敏感性：主路径在「更保守的成交假设」与「容量约束」下还成立吗？
（P2-H / P2-I，2026-10-01）

为什么需要
----------
主路径定稿数字建立在两个**从未被检验的乐观假设**上。审计纪律第 4 条写着
「任何回测结论都要过可交易性约束，理想口径只作上界」——本脚本就是去量这个上界有多松。

1. **成交假设（P2-H）**：现口径只要当日 `low ≤ buy_high` 就成交，成交价 `min(open, buy_high)`。
   但若**开盘已跌破整个买区**（`open < buy_low`），说明「回踩到买区不破」这个
   **低吸前提已经失效** —— 真实执行者会弃单，而不是去抄一个正在崩塌的价。
   原口径在这种日子照买，方向是**偏乐观**。
2. **容量假设（P2-I）**：假设资金可以无限大而市场不受影响。实际上单笔金额
   相对当日成交额太大就会滑点、甚至买不到量。

本脚本把两条都显式检验，**不改变主口径数字**（变体用的开关默认全关）。

变体
----
| 变体 | 本金 | 成交假设 | 容量约束 |
|---|---|---|---|
| V0 基准        | ¥100 万  | 现口径 | 无 |
| V1 穿透不成交  | ¥100 万  | `open < buy_low` 弃单 | 无 |
| V2 大水下基准  | ¥1000 万 | 现口径 | 无 |
| V3 大水下钳制  | ¥1000 万 | 现口径 | 单笔 ≤ 当日成交额 × 1% |
| V4 大水下双保守| ¥1000 万 | `open < buy_low` 弃单 | 单笔 ≤ 当日成交额 × 1% |

读法
----
- **V0 → V1**：P2-H 的代价（同本金，只差成交假设）；
- **V2 → V3**：P2-I 的代价（同本金，只差容量钳制）；V2 只作对照，不与 V0/V1 比 —— 本金不同；
- **V3 → V4**：两条叠加；
- **V0 的 `participation`**：容量上界的直接度量（参与率 = 单笔名义金额 / 当日成交额）。

用法
----
    E:/anaconda3/python.exe scripts/backtest_exec_reality.py \
        --news-dir data/news/backfill --start 20240101 --end 20260929
产物：`data/backtest/exec_reality_<start>_<end>.json`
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
from config.settings import DATA_DIR  # noqa: E402
from quant.screen.levels import MAX_HOLD_DAYS  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"
RESULT_DIR.mkdir(parents=True, exist_ok=True)

VARIANT_LABELS = {
    "V0": "基准（现口径，¥100万）",
    "V1": "穿透不成交（¥100万）",
    "V2": "基准（现口径，¥1000万）",
    "V3": "容量钳制 1%（¥1000万）",
    "V4": "穿透＋容量钳制（¥1000万）",
}


def _cfg(cash: float, max_pos: int, per_theme: int, max_hold: int,
         label: str, *, penetrate: bool = False,
         capacity_pct: float | None = None) -> dict:
    return {"source": "B2", "per_theme": per_theme, "max_pos": max_pos,
            "allowed_regimes": ("up", "down", "range", "unknown"),
            "max_hold": max_hold, "init_cash": cash, "label": label,
            "fill_no_penetrate": penetrate, "capacity_pct": capacity_pct}


def _brief(r: dict) -> dict:
    return {"label": r["label"], "final_equity": r["final_equity"],
            "total_return_pct": r["total_return_pct"],
            "max_drawdown_pct": r["max_drawdown_pct"],
            "n_trades": r["n_trades"], "trade_win_pct": r["trade_win_pct"],
            "trade_mean_pct": r["trade_mean_pct"],
            "trade_median_pct": r["trade_median_pct"],
            "hold_mean_days": r["hold_mean_days"],
            "participation": r.get("participation"),
            "penetration": r.get("penetration"),
            "rejects": r.get("rejects")}


def run(start: str, end: str, min_limit: int, max_themes: int, per_theme: int,
        max_pos: int, tp: float, stop: float, max_hold: int,
        news_dir: str | None, big_cash: float, capacity_pct: float) -> dict:
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, max_themes)
    regime = TX.market_regime(pro, days)
    print(f"[exec] 载入 {len(days)} 日 / {len(th_members)} 个题材板块", file=sys.stderr)

    # ★ 与主路径同源：可选并入政策消息题材（口径必须连着题材来源一起报告）
    theme_sig, msg_stats = None, None
    if news_dir:
        import hashlib
        import scripts.backtest_news_driven as ND  # noqa: E402
        pol_by_day = ND._load_policy_themes_by_day(days, news_dir)
        all_pol = set().union(*pol_by_day.values()) if pol_by_day else set()
        pol_members = ND._resolve_policy_members(pro, all_pol)
        added = 0
        for k, v in pol_members.items():
            if k not in th_members:
                th_members[k] = v
                added += 1
        theme_sig = f"msg{hashlib.md5(str(news_dir).encode('utf-8')).hexdigest()[:8]}"
        msg_stats = {"news_dir": news_dir,
                     "days_with_policy": sum(1 for v in pol_by_day.values() if v),
                     "new_themes_added": added, "themes_total": len(th_members)}
        print(f"[exec] ★ 并入消息题材：新增 {added} 个板块 → 合计 {len(th_members)} 个",
              file=sys.stderr)

    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    plan = PP.build_plans(days, mkt, lims, th_members, hist, per_theme, min_limit,
                          tp_mult=tp, stop_mult=stop, theme_sig=theme_sig)
    n_orders = sum(len(v) for v in plan.values())
    print(f"[exec] 挂单计划 {n_orders} 条（挂单池 {per_theme} 只/题材）", file=sys.stderr)

    variants = {
        "V0": _cfg(1e6, max_pos, per_theme, max_hold, VARIANT_LABELS["V0"]),
        "V1": _cfg(1e6, max_pos, per_theme, max_hold, VARIANT_LABELS["V1"],
                   penetrate=True),
        "V2": _cfg(big_cash, max_pos, per_theme, max_hold, VARIANT_LABELS["V2"]),
        "V3": _cfg(big_cash, max_pos, per_theme, max_hold, VARIANT_LABELS["V3"],
                   capacity_pct=capacity_pct),
        "V4": _cfg(big_cash, max_pos, per_theme, max_hold, VARIANT_LABELS["V4"],
                   penetrate=True, capacity_pct=capacity_pct),
    }
    out: dict[str, dict] = {}
    for k, cfg in variants.items():
        r = PP.simulate(cfg, days, mkt, hist, plan, regime)
        r["label"] = cfg["label"]
        out[k] = _brief(r)
        print("[exec] %-4s %-26s 期末%12.0f 收益%+8.2f%% 回撤%6.2f%% 交易%4d "
              "胜率%5.1f%% 参与率中位%7.4f%%"
              % (k, cfg["label"], r["final_equity"], r["total_return_pct"],
                 r["max_drawdown_pct"], r["n_trades"], r["trade_win_pct"],
                 (r.get("participation") or {}).get("p50_pct") or 0.0), file=sys.stderr)

    # ---------- 结论汇总（把「代价」直接算出来，不要让读者自己减）----------
    d_h = round(out["V1"]["total_return_pct"] - out["V0"]["total_return_pct"], 2)
    d_i = round(out["V3"]["total_return_pct"] - out["V2"]["total_return_pct"], 2)
    p50 = (out["V0"].get("participation") or {}).get("p50_pct") or 0.0
    cap_bound = (1e6 * (capacity_pct * 100) / p50) if p50 > 0 else None
    verdict = {
        "P2-H_delta_pp": d_h,
        "P2-H_penetrated_orders": out["V1"]["rejects"].get("penetrated", 0),
        "P2-I_delta_pp": d_i,
        "P2-I_capacity_clipped": out["V3"]["rejects"].get("capacity_clipped", 0),
        "participation_p50_pct": p50,
        "capacity_bound_yuan": (round(cap_bound, -4) if cap_bound else None),
        "capacity_note": (
            f"参与率中位 {p50:.4f}% ⇒ 若要求参与率 ≤ {capacity_pct*100:.1f}%，"
            f"容量上界 ≈ ¥{cap_bound:,.0f}" if cap_bound else "无参与率样本"),
    }
    return {"window": {"start": days[0], "end": days[-1], "days": len(days),
                       "min_limit": min_limit, "max_themes": max_themes,
                       "themes": len(th_members), "plan_orders": n_orders,
                       "geometry": {"tp_mult": tp, "stop_mult": stop,
                                    "max_hold": max_hold},
                       "plan_per_theme": per_theme, "max_pos": max_pos,
                       "capacity_pct": capacity_pct, "big_cash": big_cash},
            "theme_source": ("news+ladder" if news_dir else "quant_only"),
            "msg_stats": msg_stats,
            "variants": out,
            "verdict": verdict,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="执行现实性敏感性（P2-H 成交假设 / P2-I 容量）")
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None, help="不传取最近已完成交易日")
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--per-theme", type=int, default=1, help="挂单池：每个题材每天留几只")
    ap.add_argument("--max-pos", type=int, default=10, help="★ 主路径定稿 = 10")
    ap.add_argument("--tp", type=float, default=6.0, help="★ 主路径定稿 = 6.0")
    ap.add_argument("--stop", type=float, default=6.0, help="★ 主路径定稿 = 6.0")
    ap.add_argument("--max-hold", type=int, default=MAX_HOLD_DAYS)
    ap.add_argument("--news-dir", default="data/news/backfill",
                    help="并入政策消息题材（与线上 resolve_themes 同源）；传空串则纯量价")
    ap.add_argument("--big-cash", type=float, default=1e7, help="容量对照用的大本金")
    ap.add_argument("--capacity-pct", type=float, default=0.01,
                    help="单笔 ≤ 当日成交额 × 该比例")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if args.end is None:
        from config.settings import latest_trade_date
        args.end = latest_trade_date() or ""
        if not args.end:
            print("[exec] 交易日历不可用，无法确定 --end", file=sys.stderr)
            return 2
    news_dir = args.news_dir or None

    res = run(args.start, args.end, args.min_limit, args.max_themes, args.per_theme,
              args.max_pos, args.tp, args.stop, args.max_hold, news_dir,
              args.big_cash, args.capacity_pct)
    p = Path(args.out) if args.out else \
        RESULT_DIR / f"exec_reality_{args.start}_{args.end}.json"
    p.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str),
                 encoding="utf-8")
    v = res["verdict"]
    print(f"\n[exec] 结论：P2-H（穿透弃单）Δ {v['P2-H_delta_pp']:+.2f}pp，"
          f"命中 {v['P2-H_penetrated_orders']} 笔；"
          f"P2-I（容量钳制）Δ {v['P2-I_delta_pp']:+.2f}pp，钳制 {v['P2-I_capacity_clipped']} 笔")
    print(f"[exec] {v['capacity_note']}")
    print(f"[exec] → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

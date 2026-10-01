#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 买区几何寻优（2026-10-01）。

为什么做这件事（而不是「剔除穿透成交」）
----------------------------------------
P2-H 实测：主路径 110 次成交里 **46 次（42%）** 发生在「开盘跳空跌破整个买区」的日子；
把这批剔掉，收益 +146.74% → +56.31%（Δ **−90.43pp**）、回撤翻倍（16.63% → 33.09%）。

但**剔除是错的解法**：买单是**前一交易日预先挂出**的限价单（@`buy_high`），
跳空低开时它是**可成交的**（限价高于市价 ⇒ 以开盘价成交）——机制上本来就成立，
真实交易里你也会成交。所以问题不在「要不要成交」，而在 **成交价是否落在你愿意支付的区间内**。

根因是买区**本身太浅**：`buy_low` 被 `last × 0.92` 卡死
⇒ **任何超过约 8% 的跳空都必然穿透整个买区**，成交价落到你根本没打算买的价位。
⇒ 正确解法：**放宽买区下沿（下探地板 / 加宽下沿），让跳空落在区内**，
   这样「穿透成交」变成「区内成交」，成交价仍在可接受范围。

本脚本做什么
------------
在**主路径定稿几何**（`tp6/stop6·120日` + 挂单池 1 只/题材 + 仓位上限 10，同源 `--news-dir`）
下，只改**买区几何**跑网格，并且**不剔除任何成交**。每个配置报：

- 收益 / 回撤 / 笔数 / 胜率 / 单笔均
- **穿透成交占比**（`penetration.pct`）—— 买区几何对跳空的覆盖率，越低越好
- **最差单笔**与 **P2-H 敏感度**（同一配置再跑一次「穿透拒单」，看收益落差）
  ⇒ 用来判断「优化买区」是否**同时**降低了对接飞刀的依赖，而不只是把收益抬上去。

两族配置
--------
- **Z 族（改买区几何）**：地板 / 下沿 / 上沿。实测结论：**放宽地板单调掉收益**，
  因为买区变宽 ⇒ `entry_mid` 被拉低 ⇒ 止盈同步被拉低。
- **W 族（改买区 ↔ 执行口径的挂钩）**：★ 这是 Z 族失败的**根因修复**。
  挂单挂在买区**上沿**（成交价 = `min(open, buy_high)` ≈ 上沿），
  而止盈/止损锚在买区**中点** ⇒ 每笔白送 `w/2` 的止盈距离。
  W1 把基准改到上沿、W4 让止盈止损随**实际成交价**重锚（成交后再挂止损，真实交易就是这么做的）。

验收纪律
--------
`Z0`（不传 zone）必须**逐位复现**主路径定稿 **+146.74% / 回撤 16.63% / 100 笔 / 胜率 68.0%**。
不满足 ⇒ 说明参数化改动了默认口径，**必须停下**。

用法
----
    E:/anaconda3/python.exe scripts/optimize_buy_zone.py \
        --start 20240101 --end 20260930 --news-dir data/news/backfill
产物：`data/backtest/buy_zone_<start>_<end>.json`
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX  # noqa: E402
import scripts.backtest_orderflow as OF  # noqa: E402
import scripts.backtest_plan_portfolio as PP  # noqa: E402
import scripts.backtest_portfolio as PF  # noqa: E402
from config.settings import DATA_DIR  # noqa: E402
from quant.screen.levels import (  # noqa: E402
    ANCHOR_FALLBACK_ATR, ANCHOR_NEAR_ATR, MAX_HOLD_DAYS, ZONE_CAP_PCT,
    ZONE_FLOOR_PCT, ZONE_HIGH_ATR, ZONE_LOW_ATR,
)

RESULT_DIR = DATA_DIR / "backtest"
RESULT_DIR.mkdir(parents=True, exist_ok=True)

BASELINE = {
    "zone_low_atr": ZONE_LOW_ATR, "zone_high_atr": ZONE_HIGH_ATR,
    "zone_floor_pct": ZONE_FLOOR_PCT, "zone_cap_pct": ZONE_CAP_PCT,
    "anchor_fallback_atr": ANCHOR_FALLBACK_ATR, "anchor_near_atr": ANCHOR_NEAR_ATR,
}

# (标签, zone 覆盖字典 | None, 执行口径覆盖 | None)
#   zone      : None = 线上默认（现买区）；直接改 buy_low/buy_high 几何
#   cfg_extra : 只在 simulate 阶段生效（挂单价、止盈止损是否随成交价重锚）
#               —— 不改变计划的买区，只改变「买区怎么落地成订单」
GRID: list[tuple[str, dict | None, dict | None]] = [
    # ---------- Z 族：直接改买区几何 ----------
    ("Z0 现买区（基准）", None, None),
    ("Z1 地板 −12%（下沿 0.92→0.88）", {"zone_floor_pct": 0.88}, None),
    ("Z2 地板 −15%（0.92→0.85）", {"zone_floor_pct": 0.85}, None),
    ("Z3 地板 −20%（0.92→0.80）", {"zone_floor_pct": 0.80}, None),
    ("Z4 下沿 0.8ATR + 地板 −15%", {"zone_low_atr": 0.8, "zone_floor_pct": 0.85}, None),
    ("Z5 上沿 +0.8ATR（更易成交）", {"zone_high_atr": 0.8}, None),
    ("Z6 下沿 0.8 + 上沿 0.8 + 地板 −15%",
     {"zone_low_atr": 0.8, "zone_high_atr": 0.8, "zone_floor_pct": 0.85}, None),
    # ---------- W 族：不改买区宽度，改「买区 ↔ 执行口径」的挂钩方式 ----------
    #   根因：挂单挂在上沿（成交价 ≈ 上沿），止盈却锚在中点 ⇒ 每笔被吃掉 w/2。
    ("W1 止盈止损基准=买区上沿(=挂单价)", {"zone_ref": "high"}, None),
    ("W2 挂单价下移到买区中点", None, {"order_px": "entry_mid"}),
    ("W3 挂单价=中点 + 下沿0.8ATR/地板0.85",
     {"zone_low_atr": 0.8, "zone_floor_pct": 0.85}, {"order_px": "entry_mid"}),
    ("W4 止盈止损随实际成交价重锚", None, {"anchor_to_fill": True}),
    ("W5 基准=上沿 + 随成交价重锚",
     {"zone_ref": "high"}, {"anchor_to_fill": True}),
    ("W6 挂单价下移到买区下沿(基准=下沿)",
     {"zone_ref": "low"}, {"order_px": "buy_low"}),
    # ---------- R 族：只扫「基准价在买区内的相对位置」----------
    #   把 W1 的单点变成曲线，判断 Z0 是**局部最优**还是**位于斜坡上**。
    #   R0 必须与 Z0 逐位一致；R4 必须与 W1 逐位一致（互为交叉校验）。
    ("R0 基准 0.50 买区中点（=Z0）", {"zone_ref": 0.5}, None),
    ("R1 基准 0.00 买区下沿", {"zone_ref": 0.0}, None),
    ("R2 基准 0.25", {"zone_ref": 0.25}, None),
    ("R3 基准 0.75", {"zone_ref": 0.75}, None),
    ("R4 基准 1.00 买区上沿（=W1）", {"zone_ref": 1.0}, None),
]


def _cfg(cash: float, max_pos: int, per_theme: int, max_hold: int, label: str,
         penetrate: bool = False) -> dict:
    return {"source": "B2", "per_theme": per_theme, "max_pos": max_pos,
            "allowed_regimes": ("up", "down", "range", "unknown"),
            "max_hold": max_hold, "init_cash": cash, "label": label,
            "fill_no_penetrate": penetrate, "capacity_pct": None}


def _brief(r: dict, label: str) -> dict:
    return {"label": label,
            "final_equity": r["final_equity"],
            "total_return_pct": r["total_return_pct"],
            "max_drawdown_pct": r["max_drawdown_pct"],
            "n_trades": r["n_trades"], "n_fills": r.get("n_fills"),
            "trade_win_pct": r["trade_win_pct"],
            "trade_mean_pct": r["trade_mean_pct"],
            "trade_median_pct": r["trade_median_pct"],
            "hold_mean_days": r["hold_mean_days"],
            "penetration": r.get("penetration"),
            "participation_p50_pct": (r.get("participation") or {}).get("p50_pct"),
            "rejects": {k: v for k, v in (r.get("rejects") or {}).items()
                        if k in ("fill_penetrated", "penetrated", "order_expired",
                                 "no_cash", "theme_full", "already_held")}}


def run(start: str, end: str, min_limit: int, max_themes: int, per_theme: int,
        max_pos: int, tp: float, stop: float, max_hold: int,
        news_dir: str | None) -> dict:
    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, max_themes)
    regime = TX.market_regime(pro, days)
    print(f"[zone] 载入 {len(days)} 日 / {len(th_members)} 个题材板块", file=sys.stderr)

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
        msg_stats = {"news_dir": news_dir, "new_themes_added": added,
                     "themes_total": len(th_members),
                     "days_with_policy": sum(1 for v in pol_by_day.values() if v)}
        print(f"[zone] ★ 并入消息题材：新增 {added} 个 → 合计 {len(th_members)} 个",
              file=sys.stderr)

    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))

    results, plans_info = {}, {}
    t_all = time.time()
    for label, zone, xcfg in GRID:
        t0 = time.time()
        plan = PP.build_plans(days, mkt, lims, th_members, hist, per_theme, min_limit,
                              tp_mult=tp, stop_mult=stop, theme_sig=theme_sig,
                              zone=zone)
        n_orders = sum(len(v) for v in plan.values())
        cfg = _cfg(1e6, max_pos, per_theme, max_hold, label)
        cfg.update(xcfg or {})
        r = PP.simulate(cfg, days, mkt, hist, plan, regime)
        # ★ 同一配置再跑一次「穿透拒单」，量化它对该假设的敏感度
        c_rp = _cfg(1e6, max_pos, per_theme, max_hold, label, penetrate=True)
        c_rp.update(xcfg or {})
        rp = PP.simulate(c_rp, days, mkt, hist, plan, regime)
        b = _brief(r, label)
        b["plan_orders"] = n_orders
        b["h_sensitivity_pp"] = round(rp["total_return_pct"] - r["total_return_pct"], 2)
        b["h_mdd_if_excluded_pct"] = rp["max_drawdown_pct"]
        results[label] = b
        plans_info[label] = {"zone": dict(zone or {}), "exec": dict(xcfg or {})}
        print("[zone] %-40s 收益%+8.2f%% 回撤%6.2f%% 笔%4d 成交%4d 胜率%5.1f%% "
              "穿透%5.1f%% P2H落差%+8.2fpp 订单%6d  (%.0fs)"
              % (label, r["total_return_pct"], r["max_drawdown_pct"], r["n_trades"],
                 r.get("n_fills") or 0, r["trade_win_pct"],
                 (r.get("penetration") or {}).get("pct") or 0.0,
                 b["h_sensitivity_pp"], n_orders, time.time() - t0), file=sys.stderr)

    base = results[GRID[0][0]]
    # ★ 验收：**全期**跑时基准必须逐位复现主路径定稿（+146.74%/16.63%/100笔/68.0%）。
    #   短窗口（用于管线冒烟）没有可比的定稿数字 ⇒ 记为 None，不作为失败。
    is_full = (days[0] == "20240102" and days[-1] == "20260930")
    ok_baseline = None
    if is_full:
        ok_baseline = (abs(base["total_return_pct"] - 146.74) < 0.01
                       and abs(base["max_drawdown_pct"] - 16.63) < 0.01
                       and base["n_trades"] == 100
                       and abs(base["trade_win_pct"] - 68.0) < 0.01)
    # 按收益排序（确定性 tiebreak：标签升序）
    ranked = sorted(results.items(), key=lambda kv: (-kv[1]["total_return_pct"], kv[0]))
    ranked_mdd = sorted(results.items(), key=lambda kv: (kv[1]["max_drawdown_pct"], kv[0]))
    best = ranked[0]
    # ★ 交叉校验：同一口径的两种写法必须逐位一致（数值 0.5 与默认 mid；数值 1.0 与 "high"）
    #   不通过 ⇒ 说明 `zone_ref` 的分支实现不一致，必须停下。
    #   注意用 `startswith("{前缀} ")` 精确定位，别用子串（"基准=上沿" 会先命中 W5 而非 W1）。
    xcheck = {}

    def _lab(pfx: str) -> str | None:
        return next((k for k in results if k.startswith(pfx + " ")), None)

    for _a, _b in ((_lab("Z0"), _lab("R0")), (_lab("W1"), _lab("R4"))):
        if _a and _b and _a in results and _b in results:
            xcheck[f"{_b} ≡ {_a}"] = (
                abs(results[_a]["total_return_pct"] - results[_b]["total_return_pct"]) < 1e-6
                and results[_a]["n_fills"] == results[_b]["n_fills"]
                and abs(results[_a]["max_drawdown_pct"]
                        - results[_b]["max_drawdown_pct"]) < 1e-6)
    verdict = {
        "baseline_ok": ok_baseline,
        "baseline_check_scope": ("全期（可作验收）" if is_full
                                 else "短窗口（无定稿数字可比，仅冒烟）"),
        "baseline": base,
        "best_by_return": best[0], "best_return_pct": best[1]["total_return_pct"],
        "best_delta_pp": round(best[1]["total_return_pct"] - base["total_return_pct"], 2),
        "best_by_mdd": ranked_mdd[0][0],
        "rank_by_return": [k for k, _ in ranked],
        "rank_by_mdd": [k for k, _ in ranked_mdd],
        # ★ 关键：优化买区有没有**同时**降低穿透比例与 P2-H 敏感度
        "penetration_pct_baseline": (base.get("penetration") or {}).get("pct"),
        "penetration_pct_best": (best[1].get("penetration") or {}).get("pct"),
        "h_sensitivity_baseline_pp": base["h_sensitivity_pp"],
        "h_sensitivity_best_pp": best[1]["h_sensitivity_pp"],
        "cross_check": xcheck,
        "elapsed_s": round(time.time() - t_all, 1),
    }
    return {"window": {"start": days[0], "end": days[-1], "days": len(days),
                       "min_limit": min_limit, "max_themes": max_themes,
                       "themes": len(th_members),
                       "geometry": {"tp_mult": tp, "stop_mult": stop,
                                    "max_hold": max_hold},
                       "plan_per_theme": per_theme, "max_pos": max_pos,
                       "init_cash": 1e6},
            "theme_source": ("news+ladder" if news_dir else "quant_only"),
            "msg_stats": msg_stats,
            "baseline_zone": BASELINE,
            "grid_zones": plans_info,
            "results": results,
            "verdict": verdict,
            "generated_at": datetime.now().isoformat(timespec="seconds")}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="买区几何寻优（不剔除穿透成交）")
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None)
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--per-theme", type=int, default=1)
    ap.add_argument("--max-pos", type=int, default=10)
    ap.add_argument("--tp", type=float, default=6.0)
    ap.add_argument("--stop", type=float, default=6.0)
    ap.add_argument("--max-hold", type=int, default=MAX_HOLD_DAYS)
    ap.add_argument("--news-dir", default="data/news/backfill")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if args.end is None:
        from config.settings import latest_trade_date
        args.end = latest_trade_date() or ""
        if not args.end:
            print("[zone] 交易日历不可用，无法确定 --end", file=sys.stderr)
            return 2
    res = run(args.start, args.end, args.min_limit, args.max_themes, args.per_theme,
              args.max_pos, args.tp, args.stop, args.max_hold, args.news_dir or None)
    p = Path(args.out) if args.out else \
        RESULT_DIR / f"buy_zone_{args.start}_{args.end}.json"
    p.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str),
                 encoding="utf-8")
    v = res["verdict"]
    if v["baseline_ok"] is False:
        print("[zone] ✗ 基准未复现主路径定稿（+146.74%/16.63%/100笔/68.0%）—— "
              "参数化改动了默认口径，必须停下", file=sys.stderr)
    print(f"\n[zone] 基准复现：{'是' if v['baseline_ok'] else ('不适用' if v['baseline_ok'] is None else '否 ✗')}"
          f"　[{v['baseline_check_scope']}]"
          f"（{v['baseline']['total_return_pct']:+.2f}% / 回撤 "
          f"{v['baseline']['max_drawdown_pct']:.2f}% / {v['baseline']['n_trades']} 笔）")
    print(f"[zone] 收益最优：{v['best_by_return']}  {v['best_return_pct']:+.2f}%"
          f"（Δ {v['best_delta_pp']:+.2f}pp）；回撤最优：{v['best_by_mdd']}")
    print(f"[zone] 穿透占比 基准 {v['penetration_pct_baseline']}% → "
          f"最优 {v['penetration_pct_best']}%；"
          f"P2-H 落差 基准 {v['h_sensitivity_baseline_pp']:+.2f}pp → "
          f"最优 {v['h_sensitivity_best_pp']:+.2f}pp")
    _xc = v.get("cross_check") or {}
    if _xc:
        _bad = [k for k, ok in _xc.items() if not ok]
        print(f"[zone] 交叉校验（同口径两种写法须逐位一致）："
              f"{'全部通过' if not _bad else '✗ 失败 ' + '；'.join(_bad)}")
    print(f"[zone] 耗时 {v['elapsed_s']}s → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

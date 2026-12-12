#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 主路径网格寻优 —— 在「收益率优先、胜率做门槛」口径下找出最优方案。

为什么单独写一个（而不是直接用 backtest_plan_portfolio --sweep）：
  `--sweep` 只扫**离场几何**一维；而实测「挂单池大小」对结果影响 28pp 量级
  （旧版 README §2.8），仓位上限又是资金曲线的直接约束。所以要真正回答
  「哪个方案胜率与收益率综合最优」，必须做**三维网格**：
      几何(tp × stop × max_hold) × 挂单池(plan_per_theme) × 仓位上限(max_pos)

★ 口径纪律（不可违反）：
  - 造计划与模拟**全部复用** `backtest_plan_portfolio.build_plans / simulate`
    —— 不另写一份实现（否则等于换口径，结论不可比）。
  - 价位公式仍走 `quant.screen.levels.compute_levels`（与线上同源代码）。
  - `plan_per_theme` ↔ `per_theme` 两个概念严格区分：
      plan_per_theme = 造计划时每题材每天留几只候选（挂单池大小）
      per_theme      = 组合里同一题材最多同时持有几只（本脚本固定 = 1）
  - 结果落盘带**完整口径指纹**（纪律 10）：几何 / 池 / 仓位 / 门槛 / 天数 /
    min_limit / 环境开关 / order_ttl / exit_mode，缺一不可。
  - 排序 key 必须带**唯一且确定的 tiebreak**（纪律 7）：用 label 字符串兜底。

判定口径（用户 2026-10-01 定稿）：
  **收益率优先、胜率做门槛** —— 先过滤 `trade_win_pct >= MIN_WIN` 的候选，
  再在其中取 `total_return_pct` 最大者。门槛值由 `--min-win` 指定（默认 50）。
"""
from __future__ import annotations

import argparse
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
from config.settings import DATA_DIR  # noqa: E402
from quant.screen.levels import EXIT_MODE, MAX_HOLD_DAYS  # noqa: E402

RESULT_DIR = DATA_DIR / "backtest"

# ★ 默认网格。规模要可控：每次 `build_plans` 都要重算一遍全窗口。
#   几何 8 × 挂单池 3 × 仓位 4 = 96 个组合。
DEFAULT_GEOMS = [
    (3.5, 4.0, 120),
    (4.5, 5.0, 120),
    (6.0, 4.0, 120),
    (6.0, 6.0, 120),   # 历史口径 6×ATR —— ★ 非线上；线上 STOP_ATR_MULT=12.0（2026-11-02 审计更正）
    (6.0, 6.0, 250),
    (6.0, None, 120),  # 不设止损（README 纪律 8：止损非默认风控）
    (8.0, 8.0, 120),
    (8.0, 8.0, 250),
]
DEFAULT_POOLS = [1, 3, 5]
DEFAULT_POS = [10, 20, 30, 50]


def _geom_label(tp, stop, mh) -> str:
    return f"tp{tp:g}/stop{'无' if not stop else f'{stop:g}'}·{mh}日"


def _index_ret(pro, ts_code: str, start: str, end: str) -> float | None:
    """指数区间收益（%）。取不到返回 None（不伪装成 0）。"""
    try:
        df = pro.index_daily(ts_code=ts_code, start_date=start, end_date=end)
    except Exception as e:  # noqa: BLE001
        print(f"[opt] index_daily({ts_code}) 失败: {str(e)[:80]}", file=sys.stderr)
        return None
    if not len(df):
        return None
    df = df.sort_values("trade_date")
    a = float(df.iloc[0]["close"])
    b = float(df.iloc[-1]["close"])
    return round((b / a - 1) * 100, 2) if a > 0 else None


def evaluate_grid(days, mkt, lims, th_members, hist, regime,
                  geoms, pools, poss, *, min_limit, per_theme=1,
                  save_curves: bool = False, theme_sig: str | None = None):
    """跑三维网格，返回扁平结果列表（每个组合一条）。

    ★ `save_curves=True` 时同时落 `equity_curve` / `dates` —— 样本外滚动检验
      需要按子区间切净值（见 backtest_walkforward 的做法：策略无未来函数、
      配置在窗口内固定 ⇒ 子区间收益 = eq[b-1]/eq[a-1]-1，不必重跑仿真）。
      默认 False 以控制 JSON 体积（96 组 × 666 日 ≈ 数 MB）。
    ★ `theme_sig` 必须随题材来源变化（纯量价 / 含消息）—— 它进缓存指纹，
      否则会命中另一口径的旧计划（纪律 10 / 陷阱 122）。
    """
    results = []
    last: dict = {}
    for pool in pools:
        # ★ plan 只依赖 (几何, 池大小, 题材来源)，与仓位无关 —— 缓存复用。
        plan_cache: dict = {}
        for tp, stop, mh in geoms:
            key = (tp, stop, mh, pool)
            if key not in plan_cache:
                # ★★ 2026-10-01 修正：`stop=None` 的语义是「**不设止损**」，而
                #    `compute_levels(stop_atr_mult=None)` 会**回退到默认 STOP_ATR_MULT(=6)**，
                #    并不是不设止损 —— 只有 `<= 0` 才表示不设（见 levels.py 文档）。
                #    后果：网格里的 `(6.0, None, 120)`（标签「stop无」）实际用的是 6×ATR，
                #    与 `(6.0, 6.0, 120)` **plan 内容逐位相同**，两条曲线自然逐位一致。
                #    这会让人把「止损没被测试过」误读成「止损从未触发」。此处显式映射 0。
                stop_arg = 0.0 if stop is None else stop
                plan_cache[key] = PP.build_plans(
                    days, mkt, lims, th_members, hist, pool, min_limit,
                    tp_mult=tp, stop_mult=stop_arg, theme_sig=theme_sig)
            plan = plan_cache[key]
            for max_pos in poss:
                cfg = {
                    "source": "B2", "max_pos": max_pos, "per_theme": per_theme,
                    "allowed_regimes": ("up", "down", "range", "unknown"),
                    "max_hold": mh, "init_cash": PP.INIT_CASH,
                    "label": _geom_label(tp, stop, mh),
                }
                r = PP.simulate(cfg, days, mkt, hist, plan, regime)
                item = {
                    "label": _geom_label(tp, stop, mh),
                    "geom": {"tp_mult": tp, "stop_mult": stop, "max_hold": mh},
                    "plan_per_theme": pool, "max_pos": max_pos,
                    "per_theme": per_theme,
                    "total_return_pct": r["total_return_pct"],
                    "max_drawdown_pct": r["max_drawdown_pct"],
                    "cagr_pct": r["cagr_pct"],
                    "trade_win_pct": r["trade_win_pct"],
                    "trade_mean_pct": r["trade_mean_pct"],
                    "trade_geo_pct": r["trade_geo_pct"],
                    "n_trades": r["n_trades"],
                    "hold_mean_days": r["hold_mean_days"],
                    "plan_orders": sum(len(v) for v in plan.values()),
                    "final_equity": r["final_equity"],
                    # ★ 2026-10-08 补：退出原因计数（**纯增字段，不改任何计算值**）。
                    #   扫 `max_hold` 时若不知道它绑定了几次，结果就无法解释：
                    #   `timeout_close` 占比 ≈ 0 意味着期限维度根本没生效，
                    #   此时它上面的「最优点」只能是噪声。**不做这个诊断就扫期限 = 白扫**。
                    "by_reason": dict(r.get("by_reason") or {}),
                }
                if save_curves:
                    item["equity_curve"] = r["equity_curve"]
                    last["dates"] = r["dates"]
                results.append(item)
                print("[opt] %-24s 池%d 仓%-3d 收益%+8.2f%% 胜率%5.1f%% 回撤%6.2f%% 交易%4d"
                      % (_geom_label(tp, stop, mh),
                         pool, max_pos, r["total_return_pct"],
                         r["trade_win_pct"], r["max_drawdown_pct"], r["n_trades"]),
                      file=sys.stderr)
    return results, last.get("dates")


def pick_best(results, *, min_win: float, min_trades: int) -> dict:
    """收益率优先、胜率做门槛。

    tiebreak 必须唯一且确定（纪律 7）：收益率相同时依次比
    (胜率, -回撤, 池, 仓位, 几何字串)，最后用 label 兜底。
    """
    ok = [r for r in results
          if r["trade_win_pct"] >= min_win and r["n_trades"] >= min_trades]
    if not ok:
        return {"found": False, "reason": "无组合满足胜率/交易数门槛"}
    ok.sort(key=lambda r: (
        -r["total_return_pct"], -r["trade_win_pct"], r["max_drawdown_pct"],
        r["plan_per_theme"], r["max_pos"],
        r["geom"]["tp_mult"], r["geom"]["stop_mult"] or 0,
        r["geom"]["max_hold"], r["label"]))
    return {"found": True, "best": ok[0], "n_qualified": len(ok)}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="主路径网格寻优（收益率优先·胜率门槛）")
    ap.add_argument("--start", default="20240101")
    ap.add_argument("--end", default=None, help="默认取最近已完成交易日")
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--min-win", type=float, default=50.0, help="胜率门槛 %%")
    ap.add_argument("--min-trades", type=int, default=20, help="最少成交笔数")
    ap.add_argument("--per-theme", type=int, default=1, help="同题材最大同时持仓")
    ap.add_argument("--pools", default=",".join(str(x) for x in DEFAULT_POOLS),
                    help="挂单池大小候选，逗号分隔")
    ap.add_argument("--poss", default=",".join(str(x) for x in DEFAULT_POS),
                    help="仓位上限候选，逗号分隔")
    ap.add_argument("--geoms", default=None,
                    help="自定义几何 tp:stop:hold，分号分隔；stop 用 none")
    ap.add_argument("--out", default=None)
    ap.add_argument("--save-curves", action="store_true",
                    help="同时保存每日资金曲线（样本外滚动检验需要）")
    ap.add_argument("--news-dir", default=None,
                    help="★ 并入回补消息题材的目录（默认 data/news/backfill）。"
                         "给了它才与线上 `resolve_themes`（ladder ∪ 消息）同源；"
                         "不给 = 保持纯量价口径（40 个热门概念板块）")
    args = ap.parse_args()

    if args.end is None:
        from config.settings import resolve_trade_date  # noqa: E402
        args.end, _src = resolve_trade_date(None)

    geoms = DEFAULT_GEOMS
    if args.geoms:
        geoms = []
        for spec in args.geoms.split(";"):
            tp, stop, mh = spec.split(":")
            geoms.append((float(tp), None if stop == "none" else float(stop), int(mh)))
    pools = [int(x) for x in args.pools.split(",") if x.strip()]
    poss = [int(x) for x in args.poss.split(",") if x.strip()]

    start, end = args.start.replace("-", ""), args.end.replace("-", "")
    print(f"[opt] 窗口 {start} ~ {end} / 几何 {len(geoms)} × 池 {pools} × 仓 {poss} "
          f"= {len(geoms) * len(pools) * len(poss)} 组合", file=sys.stderr)

    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, args.max_themes)
    idx_close = PF.load_index(pro, start, end)
    regime = TX.market_regime(pro, days)
    print(f"[opt] 载入 {len(days)} 日 / {len(th_members)} 板块"
          f"（纯量价口径：热门概念板块）", file=sys.stderr)

    # ★★ 可选：并入政策消息题材，使回测与**线上 `resolve_themes`（ladder ∪ 消息）**
    #    同源（2026-10-01 补）。不给 --news-dir 时保持原「纯量价」口径不变。
    msg_stats = None
    if args.news_dir:
        import scripts.backtest_news_driven as ND  # noqa: E402
        pol_by_day = ND._load_policy_themes_by_day(days, args.news_dir)
        all_pol = set().union(*pol_by_day.values()) if pol_by_day else set()
        n_days_msg = sum(1 for v in pol_by_day.values() if v)
        pol_members = ND._resolve_policy_members(pro, all_pol)
        added = 0
        for k, v in pol_members.items():
            if k not in th_members:
                th_members[k] = v
                added += 1
        msg_stats = {
            "news_dir": args.news_dir,
            "days_with_policy": n_days_msg,
            "policy_themes": sorted(all_pol),
            "resolved_members": sorted(pol_members.keys()),
            "new_themes_added": added,
            "themes_total": len(th_members),
        }
        print(f"[opt] ★ 并入消息题材：{n_days_msg}/{len(days)} 日有政策消息，"
              f"去重题材 {len(all_pol)} 个，解析出成分 {len(pol_members)} 个，"
              f"新增板块 {added} 个 → 合计 {len(th_members)} 个", file=sys.stderr)
        if not pol_members:
            print("[opt] ⚠️ 消息题材解析出 0 个板块 —— 回测将退化为纯量价口径，"
                  "请检查 --news-dir 与回补数据", file=sys.stderr)

    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))

    # ★★ 题材来源指纹 —— 进 plan 缓存名与指纹，避免两种口径共用一份计划。
    #    不能只写 "news"：目录不同 ⇒ 数据不同 ⇒ 必须进指纹。
    _theme_sig = None
    if args.news_dir:
        import hashlib  # noqa: E402
        h = hashlib.md5(str(args.news_dir).encode("utf-8")).hexdigest()[:8]
        _theme_sig = f"msg{h}"

    results, _dates = evaluate_grid(days, mkt, lims, th_members, hist, regime,
                                    geoms, pools, poss, min_limit=args.min_limit,
                                    per_theme=args.per_theme,
                                    save_curves=args.save_curves,
                                    theme_sig=_theme_sig)
    _dates = _dates or list(days)

    bench = 0.0
    ds = [d for d in days if d in idx_close]
    if len(ds) >= 2:
        bench = (idx_close[ds[-1]] / idx_close[ds[0]] - 1) * 100

    # ★ 2026-10-01（P2-G）：补齐基准 —— 此前主路径只有「上证」一个基准，
    #   无法区分「策略差」与「基准选得容易」。此处对齐 backtest_plan_portfolio 的口径，
    #   再加「等权持有全部题材成分股」与「中证500」。
    eq_ret = 0.0
    n_bench = 0
    _first, _last = days[0], days[-1]
    _codes = sorted(set().union(*th_members.values()))   # 确定性顺序（纪律 7）
    _rets = []
    for _c in _codes:
        _a = (mkt.get(_first) or {}).get(_c)
        _b = (mkt.get(_last) or {}).get(_c)
        if _a and _b and _a["close"] > 0:
            _rets.append(_b["close"] / _a["close"] - 1)
    if _rets:
        eq_ret = statistics.mean(_rets) * 100
        n_bench = len(_rets)

    csi500 = _index_ret(pro, "000905.SH", start, end)

    best = pick_best(results, min_win=args.min_win, min_trades=args.min_trades)

    out = {
        "mode": "main_path_grid",
        "window": {"start": days[0], "end": days[-1], "days": len(days)},
        "dates": _dates if args.save_curves else None,
        # ★ 完整口径指纹（纪律 10）
        "fingerprint": {
            "geoms": [[g[0], g[1], g[2]] for g in geoms],
            "pools": pools, "poss": poss, "per_theme": args.per_theme,
            "min_limit": args.min_limit, "max_themes": args.max_themes,
            "order_ttl": PP.ORDER_TTL, "exit_mode": EXIT_MODE,
            "max_hold_days_const": MAX_HOLD_DAYS,
            "allowed_regimes": ["up", "down", "range", "unknown"],
            "min_win": args.min_win, "min_trades": args.min_trades,
            # ★ 题材来源口径 —— 决定本结果能否与线上直接对比（纪律 10）
            "theme_source": ("news+ladder" if args.news_dir else "quant_only"),
            "news_dir": args.news_dir,
            "sort_rule": "收益优先 → 胜率 → 回撤 → 池 → 仓位 → 几何 → label（唯一 tiebreak）",
        },
        "news_merge": msg_stats,
        "benchmark_index_pct": round(bench, 2),
        "benchmark_equal_weight_pct": round(eq_ret, 2),
        "n_bench_codes": n_bench,
        "benchmark_csi500_pct": csi500,
        "n_combos": len(results),
        "results": results,
        "best": best,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    out_path = Path(args.out) if args.out else (
        RESULT_DIR / f"main_path_grid_{start}_{end}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[opt] → {out_path}", file=sys.stderr)

    # ---- 控制台摘要 ----
    print("\n" + "=" * 82)
    print(f"主路径网格寻优  {days[0]} ~ {days[-1]}（{len(days)} 交易日）"
          f" / 门槛 min_limit={args.min_limit} / 同题材持仓 ≤{args.per_theme}")
    print(f"判定：收益率优先，胜率 ≥ {args.min_win}%，成交 ≥ {args.min_trades} 笔")
    print("-" * 82)
    top = sorted([r for r in results if r["n_trades"] >= args.min_trades],
                 key=lambda r: (-r["total_return_pct"], -r["trade_win_pct"],
                                r["max_drawdown_pct"], r["label"]))[:10]
    print(f"{'几何':22s} {'池':>3s} {'仓':>4s} {'收益%':>9s} {'胜率%':>7s} "
          f"{'回撤%':>7s} {'交易':>5s}")
    for r in top:
        print(f"{r['label']:22s} {r['plan_per_theme']:>3d} {r['max_pos']:>4d} "
              f"{r['total_return_pct']:>+9.2f} {r['trade_win_pct']:>7.1f} "
              f"{r['max_drawdown_pct']:>7.2f} {r['n_trades']:>5d}")
    print(f"{'买入持有上证':22s} {'':>3s} {'':>4s} {bench:>+9.2f}")
    print(f"{'等权持有题材成分':22s} {'':>3s} {'':>4s} {eq_ret:>+9.2f}"
          f"   （{n_bench} 只）")
    if csi500 is not None:
        print(f"{'买入持有中证500':22s} {'':>3s} {'':>4s} {csi500:>+9.2f}")
    print("-" * 82)
    if best["found"]:
        b = best["best"]
        print(f"★ 最优（收益优先·胜率≥{args.min_win}%）：{b['label']} "
              f"池{b['plan_per_theme']} 仓{b['max_pos']}")
        print(f"   收益 {b['total_return_pct']:+.2f}% / 胜率 {b['trade_win_pct']:.1f}% "
              f"/ 回撤 {b['max_drawdown_pct']:.2f}% / 交易 {b['n_trades']} "
              f"/ 单笔均 {b['trade_mean_pct']:+.3f}%")
    else:
        print(f"★ 无组合满足胜率 ≥ {args.min_win}% 且成交 ≥ {args.min_trades} 笔")
    print("=" * 82)
    return 0


if __name__ == "__main__":
    sys.exit(main())

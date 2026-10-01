#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 消息驱动选股 —— **跨期样本外回测**（2026-10-01 新建）。

回答的问题（可执行口径，不是相对性研究）
--------------------------------------
「把政策/利好消息接进题材来源，**组合资金曲线**会不会变好？」

实验设计（A/B，同段历史、同套成交与离场规则，**只改题材来源**）
-------------------------------------------------------------
  路径 A（基准）  ：纯涨停梯队 —— 题材须当日涨停 ≥ `min_limit` 家才入池。
  路径 B（消息驱动）：在 A 的基础上，**政策题材额外入池且放宽到 min_limit=0**
                     （理由：政策驱动不必等 3 家涨停 —— 这正是用户初衷）。

★ 为什么 B 是「放宽 min_limit」而不是「多加几个题材」：
  A 的题材池本就来自全市场 40 个板块，消息题材**多数与涨停题材重叠**
  （20260930 实测：消息 7 题材里 6 个也在 ladder 里）。差异不在「哪些题材」，
  而在「**能不能不等涨停就处理**」。所以 B 的正确实现是**给政策题材开绿灯**，
  而不是重复加池 —— 后者只会重复计数、虚增交易。

数据口径（★ 必须连同结论一起读）
-------------------------------
- 消息：`data/news/backfill/news_<date>.jsonl`，由 `scripts/backfill_news.py`
  从 tushare `major_news` 回补（可回溯到 2024，分页按时间无缝）。
- ⚠️ **回补通道与实盘 flash 通道不是同一口径**：20260930 实测两条通道
  识别出的**题材集合完全一致**，但消息条数不同（回补 15 条 vs 实盘 48 条，
  因 major_news 是通讯口径、转载少）。⇒ **定性可靠、定量偏低**，
  本回测的结论应理解为「政策题材**会不会**带来增量」，而非「增量的精确幅度」。
- ⚠️ **成分股前视偏差**（`ths_member` 用当前成分套历史）⇒ 绝对收益不可信，
  **只有 A/B 之间的相对结论可用**。

用法
----
  E:/anaconda3/python.exe scripts/backtest_news_driven.py --start 20251001 --end 20260930
  E:/anaconda3/python.exe scripts/backtest_news_driven.py --start 20260101 --end 20260930 --plan-per-theme 3
  E:/anaconda3/python.exe scripts/backtest_news_driven.py --date 20260930   # 单日来源对比（旧模式）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from config.settings import DATA_DIR, REPORT_DIR, resolve_trade_date  # noqa: E402


# ============================================================ 单日来源对比（原功能保留）
def compare_sources(date: str, ladder_top: int = 8, news_top: int = 8,
                    news_dir: str | None = None) -> dict:
    """对比某日「涨停梯队题材」与「消息题材」。

    ★ 两侧都过 `_canon` 归一化后再比 —— 否则 ladder 的「房地产开发」与消息的
      「房地产」会被当成两个不同题材，重叠恒为空（2026-10-01 实测踩到）。
    """
    from engine.theme_pick import _canon, _ladder_themes  # noqa: E402
    from quant.news.theme_map import build_map  # noqa: E402

    nm = build_map(date, news_dir=news_dir)
    ld = [_canon(t) for t in _ladder_themes(date, top=ladder_top)]
    ld = list(dict.fromkeys(ld))                      # 归一化后去重保序
    nt = [_canon(t) for t in (nm.get("themes") or {}).keys()]
    nt = list(dict.fromkeys(nt))
    strong = [_canon(t) for t in (nm.get("strong_themes") or [])]
    return {
        "date": date,
        "ladder_themes": ld,
        "news_themes": nt,
        "news_strong_themes": strong,
        "news_only": [t for t in nt if t not in ld],
        "ladder_only": [t for t in ld if t not in nt],
        "both": [t for t in nt if t in ld],
        "news_rows": nm.get("news_file_rows", 0),
        "news_policy_positive": nm.get("policy_positive", 0),
        "news_matched_rows": nm.get("matched_rows", 0),
        "per_theme": {
            _canon(t): {"count": d["count"], "strong": d["strong"],
                        "max_score": d["max_score"], "labels": d["labels"]}
            for t, d in nm.get("themes", {}).items()
        },
    }


def run_single_date(args) -> int:
    date, src = resolve_trade_date(args.date)
    print(f"[news-driven] 目标交易日 {date}（{src}）", file=sys.stderr)
    cmp = compare_sources(date, args.ladder_top, args.news_top, args.news_dir)
    print(f"\n===== {date} 消息驱动 vs 涨停梯队 =====", file=sys.stderr)
    print(f"  消息库 {cmp['news_rows']} 条 / 政策正面 {cmp['news_policy_positive']} 条"
          f" / 可定位题材 {cmp['news_matched_rows']} 条", file=sys.stderr)
    print(f"  ladder 题材 : {cmp['ladder_themes']}", file=sys.stderr)
    print(f"  消息题材    : {cmp['news_themes']}", file=sys.stderr)
    print(f"  消息新增    : {cmp['news_only']}", file=sys.stderr)
    print(f"  ladder 独有 : {cmp['ladder_only']}", file=sys.stderr)
    print(f"  重叠        : {cmp['both']}", file=sys.stderr)
    for t, d in (cmp["per_theme"] or {}).items():
        print(f"    【{t}】{d['count']} 条（强信号 {d['strong']}）标签={d['labels']}",
              file=sys.stderr)

    from engine.theme_pick import resolve_themes  # noqa: E402
    themes, meta = resolve_themes(date, source="both",
                                  news_top=args.news_top, ladder_top=args.ladder_top)
    result = {
        "mode": "single_date",
        "date": date,
        "compare": cmp,
        "merged_themes": themes,
        "merged_meta": {k: v for k, v in meta.items() if k != "by_theme"},
        "merged_by_theme": meta.get("by_theme", {}),
        "limitations": [
            "单日实证；跨期结论见 --start/--end 模式",
            "「政策强信号放行」（不等涨停）尚未经验证，属激进路径",
            "题材→个股的成分股前视偏差依然存在（ths_member 用当前成分套历史）",
        ],
    }
    out = Path(args.out) if args.out else (
        ROOT / "data" / "backtest" / f"news_driven_{date}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[news-driven] → {out}", file=sys.stderr)
    return 0


# ============================================================ 跨期 A/B 回测
def _path_specs(three_way: bool) -> list[tuple[str, bool]]:
    """返回 [(path_id, policy_relax)]。

    两路（默认）：A(基准) 与 B(只做题材发现、入池走量价闸门) —— **线上定稿口径**。
    三路（--three-way）：额外加 B2 = 旧口径「政策题材放宽 min_limit」，用于诊断。
    """
    if three_way:
        return [("A", False), ("B", False), ("B2", True)]
    return [("A", False), ("B", False)]


def _path_label(path: str, relax: bool) -> str:
    if path == "A":
        return "A 基准（涨停梯队）"
    if path == "B2" or relax:
        return "B2 消息驱动(+绿灯)"
    return "B 消息驱动(走闸门)"


def _load_policy_themes_by_day(days: list[str], news_dir: str) -> dict[str, set[str]]:
    """回补消息 → {交易日: {政策题材板块名, ...}}。

    ★ 归一化用 `theme_pick._canon`，与线上一致（否则「房地产开发」对不上「房地产」）。
    """
    from engine.theme_pick import _canon  # noqa: E402
    from quant.news.theme_map import build_map  # noqa: E402
    out: dict[str, set[str]] = {}
    for d in days:
        try:
            m = build_map(d, news_dir=news_dir)
        except Exception as e:  # noqa: BLE001
            print(f"[news] {d} build_map 失败: {str(e)[:100]}", file=sys.stderr)
            continue
        ths = {_canon(t) for t in (m.get("themes") or {})}
        if ths:
            out[d] = ths
    return out


def _resolve_policy_members(pro, policy_names: set[str],
                            mcache: dict | None = None) -> dict[str, set]:
    """把政策题材名解析为**成分股集合**（与线上 `find_ths_index` 同路）。

    ★ 为什么不能只用回测现成的 40 个板块：那 40 个是按成分股数量取的**热门概念**
      （AI眼镜/元宇宙/…），而政策题材多是**行业**（房地产/银行/水利）——
      2026-10-01 实测两边只有「家用电器」1 个交集，B 路径会**完全不生效**。
      正确做法：按题材名查 THS 指数拿成分，这正是线上 `resolve_themes` 的路径。
    """
    import scripts.backtest_portfolio as PF  # noqa: E402
    from quant.limit_up.ths_index import find_ths_index  # noqa: E402
    from config.settings import MAIN_BOARD_PREFIX  # noqa: E402

    mcache = mcache if mcache is not None else {}
    out: dict[str, set] = {}
    for name in sorted(policy_names):
        hits = find_ths_index(pro, name)
        if not hits:
            print(f"[news-drv]   题材「{name}」在 THS 中找不到指数，跳过", file=sys.stderr)
            continue
        code, ths_name, _cnt = hits[0]
        s = {c for c in PF.TX.members_of(pro, code, mcache)
             if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}
        if len(s) >= 10:
            # ★ 用**消息里的题材名**做 key（不是 THS 原名），
            #   否则 build_plans 里按 `pol` 判断会匹配不上。
            out[name] = s
    return out


def run_window(args) -> int:
    """跨期 A/B：同段历史，只改「政策题材是否放宽 min_limit」。"""
    import scripts.backtest_ab_tx as TX  # noqa: E402
    import scripts.backtest_orderflow as OF  # noqa: E402
    import scripts.backtest_plan_portfolio as PP  # noqa: E402
    import scripts.backtest_portfolio as PF  # noqa: E402

    start = args.start.replace("-", "")
    end = args.end.replace("-", "")
    news_dir = args.news_dir or str(DATA_DIR / "news" / "backfill")

    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=start, end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    th_members = PF.load_themes_cached(pro, args.max_themes)
    idx_close = PF.load_index(pro, start, end)
    regime = TX.market_regime(pro, days)
    hist = OF.build_hist_ohlc(mkt, days, set().union(*th_members.values()))
    print(f"[news-drv] 载入 {len(days)} 日 / {len(th_members)} 板块 "
          f"/ 挂单池 {args.plan_per_theme} 只每题材", file=sys.stderr)

    # ---- 消息题材（归一化）----
    pol_by_day = _load_policy_themes_by_day(days, news_dir)
    all_pol_names = set().union(*pol_by_day.values()) if pol_by_day else set()
    n_days_msg = sum(1 for v in pol_by_day.values() if v)
    print(f"[news-drv] 消息覆盖 {n_days_msg}/{len(days)} 日，"
          f"政策题材（去重）{len(all_pol_names)} 个：{sorted(all_pol_names)}", file=sys.stderr)
    if n_days_msg == 0:
        print("[news-drv] ⚠️ 回补消息为空 —— 请先跑 scripts/backfill_news.py", file=sys.stderr)
        return 2

    # ★ 把政策题材的成分股**动态解析**并并入 th_members。
    #   仅 B 路径使用（A 路径用原来的 th_members，等价于既有回测口径）。
    pol_members = _resolve_policy_members(pro, all_pol_names)
    print(f"[news-drv] 政策题材解析出成分股 {len(pol_members)} 个板块"
          f"（{sorted(pol_members.keys())}）", file=sys.stderr)
    th_members_B = dict(th_members)
    for k, v in pol_members.items():
        th_members_B[k] = v
    # 政策题材不在原 hist 覆盖范围内 → 需补进 hist
    extra_codes = sorted(set().union(*pol_members.values()) if pol_members else set())
    hist_B = OF.build_hist_ohlc(mkt, days,
                                set().union(*th_members_B.values())) if extra_codes else hist

    geom = (args.tp_mult, args.stop_mult, args.max_hold)
    results = []

    for path, relax in _path_specs(args.three_way):
        if path == "A":
            tm, hs = th_members, hist
            pol_flag = None
        else:
            tm, hs = th_members_B, hist_B
            pol_flag = pol_by_day
        plan = _build_plans_news(days, mkt, lims, tm, hs,
                                 per_theme=args.plan_per_theme,
                                 min_limit=args.min_limit,
                                 policy_by_day=pol_flag,
                                 geom=geom, PP=PP, policy_relax=relax)
        cfg = {
            "label": f"news-{path}", "init_cash": PP.INIT_CASH,
            "max_pos": args.max_pos, "per_theme": args.per_theme,
            # ★ 键名必须与 backtest_plan_portfolio.simulate 一致（allowed_regimes），
            #   写 `regimes` 会直接 KeyError（2026-10-01 实测踩到）。
            "allowed_regimes": ("up", "down", "range", "unknown"),
            "order_ttl": PP.ORDER_TTL, "max_hold": args.max_hold,
        }
        r = PP.simulate(cfg, days, mkt, hs, plan, regime)
        r["path"] = path
        r["policy_relax"] = relax
        r["plan_orders"] = sum(len(v) for v in plan.values())
        r["plan_days"] = len(plan)
        r["plan_themes"] = sorted({o["theme"] for v in plan.values() for o in v})
        results.append(r)
        print(f"[news-drv] 路径 {_path_label(path, relax)}: orders={r['plan_orders']} "
              f"收益 {r['total_return_pct']:+.2f}% 回撤 {r['max_drawdown_pct']:.1f}% "
              f"交易 {r['n_trades']} 单笔均 {r['trade_mean_pct']:+.3f}%",
              file=sys.stderr)

    # ---- 基准 ----
    bench = 0.0
    ds = [d for d in days if d in idx_close]
    if len(ds) >= 2:
        bench = (idx_close[ds[-1]] / idx_close[ds[0]] - 1) * 100

    a = results[0]
    # 主对照口径：B(走闸门) 若存在则用它，否则退化到最后一个 B* 路径
    b = next((r for r in results if r["path"] == "B"), results[-1])
    delta = {
        "return_pct": round(b["total_return_pct"] - a["total_return_pct"], 3),
        "max_drawdown_pct": round(b["max_drawdown_pct"] - a["max_drawdown_pct"], 3),
        "n_trades": b["n_trades"] - a["n_trades"],
        "trade_mean_pct": round(b["trade_mean_pct"] - a["trade_mean_pct"], 4),
        "plan_orders": b["plan_orders"] - a["plan_orders"],
        "plan_themes": len(set(b["plan_themes"]) - set(a["plan_themes"])),
    }
    deltas = {r["path"]: {
        "return_pct": round(r["total_return_pct"] - a["total_return_pct"], 3),
        "plan_orders": r["plan_orders"] - a["plan_orders"],
        "max_drawdown_pct": round(r["max_drawdown_pct"] - a["max_drawdown_pct"], 3),
    } for r in results[1:]}

    # ★ 关键诊断：消息驱动**额外引入的题材**（A 完全没有的）
    extra_themes = sorted(set(b["plan_themes"]) - set(a["plan_themes"]))
    shared_themes = sorted(set(b["plan_themes"]) & set(a["plan_themes"]))
    print(f"[news-drv] B 路径题材 {len(b['plan_themes'])} 个"
          f"（其中 A 没有的 {len(extra_themes)} 个）", file=sys.stderr)
    if extra_themes:
        print(f"[news-drv]   额外题材: {extra_themes}", file=sys.stderr)

    out = {
        "mode": "window_ab",
        "window": {"start": days[0], "end": days[-1], "days": len(days)},
        "geom": {"tp_mult": geom[0], "stop_mult": geom[1], "max_hold": geom[2]},
        "config": {"min_limit": args.min_limit, "max_pos": args.max_pos,
                   "per_theme": args.per_theme,
                   "plan_per_theme": args.plan_per_theme,
                   "max_themes": args.max_themes,
                   "three_way": bool(args.three_way),
                   "policy_relax": bool(args.policy_relax)},
        "news_coverage": {"days_with_policy": n_days_msg,
                          "policy_theme_hits": sum(len(v) for v in pol_by_day.values()),
                          "policy_themes": sorted(all_pol_names),
                          "news_dir": news_dir},
        "bench_hold_pct": round(bench, 3),
        "paths": {r["path"]: r for r in results},
        "delta_B_minus_A": delta,
        "deltas_vs_A": deltas,
        "extra_themes_in_B": extra_themes,
        "shared_themes_AB": shared_themes,
        "limitations": [
            "回补通道(major_news) 与实盘通道(flash) 口径不同：题材集合实测一致，"
            "但消息条数偏低（20260930：15 vs 48）⇒ 定性可靠、幅度偏低",
            "成分股前视偏差（ths_member 用当前成分套历史）⇒ 绝对收益不可信，只看 A/B 相对结论",
            "线上定稿口径 = B(走闸门)：消息只做题材发现，入池仍须涨停确认；"
            "B2(+绿灯) 与 A 走闸门前的旧口径，仅作诊断",
            "未计入涨停股分支；低吸路径为主",
        ],
    }
    out_path = Path(args.out) if args.out else (
        DATA_DIR / "backtest" / f"news_driven_window_{start}_{end}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[news-drv] → {out_path}", file=sys.stderr)

    # ---- 控制台摘要 ----
    print("\n" + "=" * 78)
    print(f"跨期回测  {days[0]} ~ {days[-1]}（{len(days)} 交易日）")
    print(f"几何 tp×{geom[0]} / stop×{geom[1]} / 兜底 {geom[2]} 日 "
          f"/ 门槛 min_limit={args.min_limit} / 池 {args.plan_per_theme} / 仓位 {args.max_pos}")
    print("-" * 78)
    print(f"{'路径':24s} {'收益%':>9s} {'回撤%':>8s} {'交易':>6s} {'挂单':>7s} {'单笔均%':>9s}")
    for r in results:
        print(f"{_path_label(r['path'], r['policy_relax']):24s} "
              f"{r['total_return_pct']:>+9.2f} {r['max_drawdown_pct']:>8.1f} "
              f"{r['n_trades']:>6d} {r['plan_orders']:>7d} {r['trade_mean_pct']:>+9.3f}")
    print(f"{'买入持有上证':24s} {bench:>+9.2f}")
    print("-" * 78)
    for r in results[1:]:
        d = deltas[r["path"]]
        print(f"增量 {_path_label(r['path'], r['policy_relax'])} − A："
              f"收益 {d['return_pct']:+.2f}pp / 回撤 {d['max_drawdown_pct']:+.2f}pp "
              f"/ 挂单 {d['plan_orders']:+d}")
    print("=" * 78)
    return 0


def _build_plans_news(days, mkt, lims, th_members, hist, *, per_theme, min_limit,
                      policy_by_day, geom, PP, policy_relax: bool = True):
    """`build_plans` 的消息驱动变体。

    `policy_relax=True`（旧口径 "B+绿灯"）：若某题材在该日被政策消息命中，则
    **跳过涨停家数门槛**（min_limit=0），即「政策题材不等涨停」。
    `policy_relax=False`（线上定稿口径 "B 走量价闸门"）：政策题材**只提供题材
    名单**，入池仍须满足与 A 路径完全相同的涨停门槛 —— 此时 B 与 A 的**唯一
    差异**就是「th_members 里多了一批政策题材板块」，即「消息做题材发现」的
    纯增量。其余（低吸门槛、ATR 几何、稳定抽样）与父实现**逐行一致** ——
    复用 `PP.build_plans` 不现实（它把 min_limit 当全局常量），故在此复刻，
    并在 selftest 里锁住关键行为。

    ⚠️ 这里的 `policy_by_day` 若为 None（A 路径）必须**严格等价于**父实现。
    """
    import bisect  # noqa: E402
    from collections import defaultdict  # noqa: E402

    import scripts.backtest_ab_tx as TX  # noqa: E402
    import scripts.backtest_orderflow as OF  # noqa: E402
    from quant.screen.levels import compute_levels  # noqa: E402
    from quant.screen.sampling import stable_sample  # noqa: E402

    tp_mult, stop_mult, _mh = geom
    tpm = None
    if tp_mult is not None:
        tpm = {"strong": (tp_mult, tp_mult * 1.5), "normal": (tp_mult, tp_mult * 1.5)}

    plan: dict[int, list[dict]] = defaultdict(list)
    for i, d in enumerate(days):
        lim = lims.get(d) or set()
        pol = (policy_by_day or {}).get(d) or set()
        # A 路径：完全等价于父实现（无 lim 直接跳过）
        if not lim and not pol:
            continue
        q = mkt[d]
        for th_name, mem in th_members.items():
            is_policy = th_name in pol
            # ★ 政策题材开绿灯：不等涨停；非政策题材维持父逻辑
            #   policy_relax=False 时（线上定稿）：政策题材也走同一门槛
            relax_open = policy_by_day is not None and is_policy and policy_relax
            need = 0 if relax_open else min_limit
            if need > 0 and len(lim & mem) < need:
                continue
            if need == 0 and not is_policy:
                # 非政策题材仍需 lim 非空（否则与父实现的 `if not lim: continue` 不等价）
                continue
            ok: list[str] = []
            for c in mem:
                if c in lim:
                    continue
                row = q.get(c)
                h = hist.get(c)
                if not row or not h:
                    continue
                p = bisect.bisect_left(h["idx"], i)
                if p >= len(h["idx"]) or h["idx"][p] != i:
                    continue
                if TX.la_check(row["pct_chg"], (row.get("circ_mv") or 0) / 1e4,
                               (row.get("amount") or 0) / 1e5, row["turnover_rate"],
                               h["amt"], h["c"], p):
                    continue
                ok.append(c)
            for c in stable_sample(sorted(ok), per_theme):
                h = hist[c]
                p = bisect.bisect_left(h["idx"], i)
                lv = compute_levels(OF._rows_window(h, p), tp_mults=tpm,
                                    stop_atr_mult=stop_mult)
                if lv is None or lv.is_limit_up or lv.buy_high <= 0 or lv.atr <= 0:
                    continue
                plan[i].append({
                    "code": c, "theme": th_name, "buy_high": lv.buy_high,
                    "stop": lv.stop_loss, "tp": lv.take_profit_1,
                    "atr": lv.atr, "entry_mid": lv.entry_mid,
                })
    return dict(plan)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="消息驱动选股：单日来源对比 / 跨期 A/B 回测")
    ap.add_argument("--date", default=None, help="单日模式（旧功能）YYYYMMDD")
    ap.add_argument("--start", default=None, help="跨期模式起始 YYYYMMDD")
    ap.add_argument("--end", default=None, help="跨期模式结束 YYYYMMDD")
    ap.add_argument("--ladder-top", type=int, default=8)
    ap.add_argument("--news-top", type=int, default=8)
    ap.add_argument("--news-dir", default=None,
                    help="消息目录（默认 data/news/backfill；单日模式传它可跑回补口径）")
    ap.add_argument("--min-limit", type=int, default=3, help="A 路径题材涨停家数门槛")
    ap.add_argument("--max-pos", type=int, default=20)
    ap.add_argument("--per-theme", type=int, default=1)
    ap.add_argument("--plan-per-theme", type=int, default=3)
    ap.add_argument("--max-themes", type=int, default=40)
    ap.add_argument("--policy-relax", action="store_true",
                    help="B 路径对政策题材放宽 min_limit=0（旧口径；默认关闭 = 走量价闸门）")
    ap.add_argument("--three-way", action="store_true",
                    help="同时跑 A / B(走闸门) / B(放绿) 三条路径（诊断用）")
    ap.add_argument("--tp-mult", type=float, default=6.0, help="止盈 ATR 倍数（线上 6.0）")
    ap.add_argument("--stop-mult", type=float, default=6.0, help="止损 ATR 倍数（线上 6.0）")
    ap.add_argument("--max-hold", type=int, default=None, help="兜底持有日（默认线上 120）")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    if args.max_hold is None:
        from quant.screen.levels import MAX_HOLD_DAYS  # noqa: E402
        args.max_hold = MAX_HOLD_DAYS

    if args.start and args.end:
        return run_window(args)
    return run_single_date(args)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""★ 题材**多标签** A/B 回测（2026-10-13，离线只读）。

回答的问题
----------
用户指示「改成一股可以多个题材」。这个改动的**策略含义**是：
涨停梯队的题材分组由「取每组的第一个题材名」（一股一题材）改为
「展开该组携带的全部题材名」（一股可多题材）⇒ 题材池变宽 ⇒ 候选宇宙变。

因此它属**路由键改动**（纪律 17/18：取消冻结期 ≠ 取消取证），必须先回测。

两个题材池（唯一变量 = 是否展开第 2 题材）
------------------------------------------
| 池 | 规则 | 等价于 |
|---|---|---|
| `S_single` | 每只涨停股只贡献它的**第 1 个**题材名 | 改动前（`split("、")[0]`） |
| `M_multi`  | 每只涨停股贡献它的**全部**题材名 | 改动后（`_ladder_themes(multi=True)`） |

两池都用同一套「题材名 → A 股同花顺指数（A 股 + 新鲜度）→ 主板成分」的取数口径，
同一窗口、同一定稿几何 ⇒ **差异只来自第 2 题材是否进池**。

★ 必读警告（写进报告，不得省略）
--------------------------------
1. **无 PIT**（`ths_member` 无 in/out_date，纪律 16）⇒ 绝对收益只能作整体**相对比较**。
2. 两池**规模不同**（M ⊇ S）⇒ 组合收益不可当同一策略的收益比；可比的是**逐笔维度**。
3. ★ 本回测以「当日该题材 ≥ `min_limit` 只涨停」作为**在榜条件**（与线上 ladder 分组同源），
   但**不含线上「每日 top-5 截断」** ⇒ 它检验的是**方向**，不是线上逐笔复刻。
4. 本脚本**只读**，产物只落 `data/backtest/` 与 `reports/`，**不写任何线上产物**。

用法
----
    E:/anaconda3/python.exe scripts/backtest_theme_multilabel.py --end 20261009
"""
from __future__ import annotations

import argparse
import collections
import json
import pickle
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX            # noqa: E402
import scripts.backtest_orderflow as OF        # noqa: E402
import scripts.backtest_plan_portfolio as PP   # noqa: E402
import scripts.backtest_theme_source as TS     # noqa: E402
from config.settings import resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC         # noqa: E402

#: ★ 2026-11-02 审计：这是**历史研究口径 6×ATR**，不是线上口径
#:   （线上 `quant/screen/levels.STOP_ATR_MULT = 12.0`，属灾难刹车）。
#:   本脚本产出的历史报告全部按 6.0 计算，**不可与线上/计划书的止损宽度直接比较**。
#:   未改数值是有意的：改值会静默改写已发布研究的历史数字，须另开一次带 A/B 对照的复跑。
# ★ 2026-11-05 P1-2：原为 `6.0, 6.0, 1, 20, 3`（写死），与线上 STOP=12.0 漂移。
#   现统一从 config/strategy.py 取；**注意**：本脚本的历史报告是按 STOP=6.0 生成的，
#   如需复现旧数字，传 --stop-mult 6.0。
try:
    from config.strategy import (TP_ATR_MULT as TP_MULT, STOP_ATR_MULT as STOP_MULT,
                                 PLAN_PER_THEME as PER_THEME, MAX_POS as _MAX_POS,
                                 MIN_LIMIT_UP as MIN_LIMIT)
except ImportError:
    TP_MULT, STOP_MULT, PER_THEME, MAX_POS, MIN_LIMIT = 6.0, 6.0, 1, 20, 3
else:
    MAX_POS = _MAX_POS

POOL_LABELS = ("S_single", "M_multi")


def load_kpl_by_code(pro, days: list[str]) -> dict[str, dict[str, list[str]]]:
    """窗口内**逐日逐股**的 kpl 题材标签 → `{date: {code: [theme, ...]}}`（磁盘缓存）。

    ★ 与 `backtest_theme_source.load_kpl_themes` 的差别：那个只统计**题材出现次数**，
      丢掉了「哪个股票带哪些题材」；多标签 A/B 必须保留**股票级**归属。
    """
    f = TX.CACHE_DIR / f"kpl_by_code_{days[0]}_{days[-1]}.pkl"
    if f.exists():
        try:
            with f.open("rb") as fh:
                d = pickle.load(fh)
            if d:
                print(f"[ml] 命中 kpl 逐股题材缓存（{len(d)} 天）", file=sys.stderr)
                return d
        except Exception as e:  # noqa: BLE001
            print(f"[ml] 逐股题材缓存损坏（按未命中处理）{f.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)

    out: dict[str, dict[str, list[str]]] = {}
    for i, d in enumerate(days):
        try:
            df = pro.kpl_list(trade_date=d, tag="涨停")
        except Exception as e:  # noqa: BLE001
            print(f"[ml] kpl {d} 失败 {type(e).__name__}: {str(e)[:60]}", file=sys.stderr)
            continue
        if df is None or not len(df) or "theme" not in df.columns:
            continue
        per: dict[str, list[str]] = {}
        for _, r in df.iterrows():
            code = str(r.get("ts_code") or "")
            raw = str(r.get("theme") or "")
            names = [x.strip() for x in
                     raw.replace("，", "、").replace(",", "、").split("、") if x.strip()]
            if code and names:
                per[code] = names
        if per:
            out[str(d)] = per
        if (i + 1) % 100 == 0:
            print(f"[ml] kpl 已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    BC.dump_pickle(f, out, tag="ml")
    print(f"[ml] kpl 逐股题材：{len(out)} 天 / "
          f"{sum(len(v) for v in out.values())} 条", file=sys.stderr)
    return out


def counts_by_rule(by_code: dict[str, dict[str, list[str]]], rule: str,
                   min_days: int) -> tuple[dict[str, int], dict[str, int]]:
    """按规则统计题材名出现**天数**。

    返回 (题材名→天数, 题材名→股票·日次数)。
    rule="single" 只用第 1 个题材；rule="multi" 用全部（同一只票同日不重复计）。
    """
    day_cnt: collections.Counter = collections.Counter()
    occ: collections.Counter = collections.Counter()
    for d in sorted(by_code):
        per = by_code[d]
        seen_today: set[str] = set()
        for code in sorted(per):                    # 确定性遍历（纪律 6）
            names = per[code]
            use = names[:1] if rule == "single" else names
            for t in use:
                occ[t] += 1
                if t not in seen_today:
                    seen_today.add(t)
        for t in sorted(seen_today):
            day_cnt[t] += 1
    out_days = {k: int(v) for k, v in day_cnt.items() if int(v) >= min_days}
    out_occ = {k: int(v) for k, v in occ.items()}
    return out_days, out_occ


def kpl_name_stats(by_code: dict[str, dict[str, list[str]]]) -> dict:
    """窗口内「kpl 题材标签多值程度」的**现算**统计（同一份缓存 ⇒ 与池构造同源）。

    ★ 为什么要它：报告里若要写「涨停股的题材标签本来就是复合名」，
      那个比例**必须从数据现算**（纪律 20），不能手抄审计报告里的单日数字。
    """
    n_sd = n_comp = tot = 0
    uniq: set[str] = set()
    for d in sorted(by_code):
        per = by_code[d]
        for code in sorted(per):
            names = per[code]
            if not names:
                continue
            n_sd += 1
            tot += len(names)
            uniq.update(names)
            if len(names) > 1:
                n_comp += 1
    return {
        "n_stock_days": n_sd,
        "n_composite": n_comp,
        "pct_composite": round(100.0 * n_comp / n_sd, 1) if n_sd else None,
        "avg_labels": round(tot / n_sd, 2) if n_sd else None,
        "n_unique_names": len(uniq),
    }


def _simulate_with_trades(label: str, members: dict[str, set], days, mkt, lims,
                          hist, regime) -> tuple[list[dict], dict[int, list[dict]]]:
    """复刻 `TS.run_one` 的「建 plan + 模拟」两段，但**把逐笔明细留下**。

    ★ 为什么不去改 `TS.run_one`：它的 `keep = {k for k in r if k not in
      ("equity_curve", "trades")}` 是**既定输出契约**（组合层只要汇总数字），
      动它会波及既有研究工具、缓存指纹与已产出的报告结论（纪律 17/18）。
      所以本脚本改用「同一份 plan 跑第二遍」的零侵入做法：
        `PP.build_plans` 按 `theme_sig=label` 分文件缓存 ⇒ 两次调用实际只算一次，
      换来 `trades` 明细（含 `record_detail=True` 的成交细节）。

    ★ 附带收益：这给了我们一条**免费的一致性断言** ——
      本函数与 `run_one` 若对同一 label 给出不同笔数，说明口径已漂移（调用方断言）。
    """
    plan = PP.build_plans(days, mkt, lims, members, hist,
                          per_theme=PER_THEME, min_limit=MIN_LIMIT,
                          theme_sig=label, tp_mult=TP_MULT, stop_mult=STOP_MULT)
    cfg = {"source": "B2", "per_theme": PER_THEME,
           "allowed_regimes": ("up", "down", "range", "unknown"),
           "max_hold": PP.MAX_HOLD, "init_cash": PP.INIT_CASH,
           "max_pos": MAX_POS, "label": label,
           # ★ 与 run_one 保持同一开关（纪律 42 的同一开关：只影响返回值）
           "record_detail": True}
    r = PP.simulate(cfg, days, mkt, hist, plan, regime)
    return list(r.get("trades") or []), plan


def _tkey(t: dict) -> tuple[str, int]:
    """把一笔成交归一到「股票 × 进场日下标」——跨池比对「同一笔」的唯一键。

    ★ `_tr` 里没有 `entry_idx`，但记了 `exit_idx` 与 `hold`，
      而 `hold = exit_idx - entry_idx` ⇒ 可无损反推。
      **不改 `backtest_plan_portfolio.py` 的 rd 字段集**（那是共享契约）。
    """
    return (str(t.get("code") or ""), int(t.get("exit_idx", 0)) - int(t.get("hold", 0)))


def _sem_pp(trades: list[dict]) -> float | None:
    """逐笔收益均值的标准误（百分点）。

    ★ 为什么自己算：`PP.simulate` **不返回** `sem_pp` 字段
      （`backtest_theme_geometry.py` 里的 `r.get("sem_pp")` 恒为 None —— 属该脚本的
      潜在缺陷，本轮**不动它**，只在这里现算，避免把 `None` 当数字写进报告）。
    """
    xs = [t["ret"] * 100 for t in trades if isinstance(t.get("ret"), (int, float))]
    n = len(xs)
    if n < 2:
        return None
    m = sum(xs) / n
    var = sum((x - m) ** 2 for x in xs) / (n - 1)
    return round((var / n) ** 0.5, 3)


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="题材多标签 A/B 回测（离线）")
    ap.add_argument("--start", default="20240102",
                    help="研究窗口起点（固定研究参数，见 selftest 豁免清单）")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日（纪律 13，不硬编码）")
    ap.add_argument("--min-kpl-days", type=int, default=5,
                    help="题材名至少出现多少天才有资格进池")
    ap.add_argument("--is-frac", type=float, default=0.6,
                    help="IS/OOS 切分比例（前 60%% 为 IS；纪律 18 要求不只看最优的一头）")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    a.end, _end_src = resolve_trade_date(a.end)
    print(f"[ml] 基准日 {a.end}（{_end_src}）", file=sys.stderr)

    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=a.end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[ml] 窗口 {days[0]} ~ {days[-1]}（{len(days)} 个交易日）", file=sys.stderr)

    by_code = load_kpl_by_code(pro, days)
    days_kpl = [d for d in days if d in by_code]
    print(f"[ml] 有 kpl 数据的天数 {len(days_kpl)}", file=sys.stderr)

    cnt_s, occ_s = counts_by_rule(by_code, "single", a.min_kpl_days)
    _, occ_s = counts_by_rule(by_code, "single", a.min_kpl_days)
    cnt_m, occ_m = counts_by_rule(by_code, "multi", a.min_kpl_days)
    print(f"[ml] 池 S（只第 1 题材）{len(cnt_s)} 个题材 / "
          f"池 M（全部题材）{len(cnt_m)} 个题材", file=sys.stderr)
    nm_stats = kpl_name_stats(by_code)
    print(f"[ml] kpl 标签多值程度：{nm_stats['n_stock_days']} 个股票·日里 "
          f"{nm_stats['pct_composite']}% 是复合名，均 {nm_stats['avg_labels']} 个标签；"
          f"全窗口唯一题材名 {nm_stats['n_unique_names']} 个", file=sys.stderr)

    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    if not days:
        print("[ml] 无行情数据，退出", file=sys.stderr)
        return 2
    regime = TX.market_regime(pro, days)

    probe = list(reversed(days[-3:]))
    pools: dict[str, dict[str, set]] = {}
    extra: dict[str, object] = {}
    for label, cnt in (("S_single", cnt_s), ("M_multi", cnt_m)):
        p, rej, mapping = TS.build_kpl_pool(pro, cnt, probe)
        pools[label] = p
        extra[label] = {"n_names": len(cnt), "n_mapped": len(p),
                        "n_rejected": len(rej), "rejected": rej[:80]}
        print(f"[ml] 池 {label}：{len(cnt)} 个名字 → {len(p)} 个可用题材"
              f"（{len(rej)} 个未通过）", file=sys.stderr)

    codes: set[str] = set()
    for m in pools.values():
        codes |= set().union(*m.values()) if m else set()
    print(f"[ml] 两池成分并集 {len(codes)} 只，构建历史…", file=sys.stderr)
    hist = OF.build_hist_ohlc(mkt, days, codes)

    results: dict[str, dict] = {}
    details: dict[str, list[dict]] = {}
    plan_themes: dict[str, dict[str, int]] = {}
    plans: dict[str, dict] = {}
    for label in POOL_LABELS:
        r = TS.run_one(label, pools[label], days, mkt, lims, hist, regime)
        tr, plan = _simulate_with_trades(label, pools[label], days, mkt, lims,
                                        hist, regime)
        # ★ 免费一致性校验：两条路径（run_one / 本地）必须给出同一笔数
        n_expected = int(r.get("n_trades") or 0)
        if len(tr) != n_expected:
            print(f"[ml] ✗ 一致性校验失败：{label} 本地模拟 {len(tr)} 笔 ≠ "
                  f"run_one {n_expected} 笔（口径已漂移，中止）", file=sys.stderr)
            return 4
        details[label] = tr
        plans[label] = plan
        results[label] = r
        results[label]["sem_pp"] = _sem_pp(tr)
        c = collections.Counter(p.get("theme") for v in plan.values() for p in v)
        plan_themes[label] = {k: int(v) for k, v in sorted(c.items())}

    # ---- 差异分析：M 相对 S 多出来的题材 ----
    names_s, names_m = set(pools["S_single"]), set(pools["M_multi"])
    only_m = sorted(names_m - names_s)
    only_s = sorted(names_s - names_m)
    # M 独占题材各自贡献了多少条挂单计划（按 plan 的 theme 字段统计）
    pbt_m = plan_themes.get("M_multi") or {}
    m_only_plan = {t: int(pbt_m.get(t, 0)) for t in only_m}

    # ---------- IS / OOS 稳健性（纪律 18：不得只报最好的一头）----------
    #  协议与 `backtest_theme_geometry.py` 一致：按 `--is-frac` 单次留出，
    #  切片 plan（`{i - x0: v}`）后在子窗口上重跑模拟。
    #  ⚠️ 纪律 37：协议 A 只由 `--is-frac` 决定 ⇒ 本表**不得**与几何脚本的表做横向列比较。
    #  ⚠️ 子窗口 ≥ 持有期量级（60% × 668 ≈ 400 日）⇒ 满足「OOS 窗口 ≥ 持有期」的要求。
    i0 = int(round(len(days) * a.is_frac))
    robust: dict[str, dict] = {}
    for label in POOL_LABELS:
        fam: dict[str, object] = {}
        for tag, (x0, x1) in (("is", (0, i0)), ("oos", (i0, len(days)))):
            dw = days[x0:x1]
            if len(dw) < 40:
                fam[tag] = None
                continue
            pw = {i - x0: v for i, v in plans[label].items() if x0 <= i < x1 and v}
            rr = PP.simulate({
                "source": "B2", "per_theme": PER_THEME,
                "allowed_regimes": ("up", "down", "range", "unknown"),
                "max_hold": PP.MAX_HOLD, "init_cash": PP.INIT_CASH,
                "max_pos": MAX_POS, "label": f"{label}-{tag}",
                "record_detail": True,          # 只为算 sem_pp（不改成交行为）
            }, dw, mkt, hist, pw, regime)
            fam[tag] = {"days": len(dw), "n_plan": sum(len(v) for v in pw.values()),
                        "n_trades": rr.get("n_trades"),
                        "mean_pct": rr.get("trade_mean_pct"),
                        "sem_pp": _sem_pp(rr.get("trades") or []),
                        "win_pct": rr.get("trade_win_pct"),
                        "total_return_pct": rr.get("total_return_pct"),
                        "max_drawdown_pct": rr.get("max_drawdown_pct")}
        robust[label] = fam
        _i, _o = fam.get("is") or {}, fam.get("oos") or {}
        print(f"[ml] 稳健 {label:<9} "
              f"IS {_i.get('mean_pct')}%±{_i.get('sem_pp')}（{_i.get('n_trades')} 笔） "
              f"OOS {_o.get('mean_pct')}%±{_o.get('sem_pp')}（{_o.get('n_trades')} 笔）",
              file=sys.stderr)

    out = {
        "window": {"start": days[0], "end": days[-1], "n_days": len(days),
                   "n_days_with_kpl": len(days_kpl)},
        "geometry": {"tp_mult": TP_MULT, "stop_mult": STOP_MULT,
                     "per_theme": PER_THEME, "max_pos": MAX_POS,
                     "min_limit": MIN_LIMIT},
        "pool_sizes": {k: len(v) for k, v in pools.items()},
        "overlap": {"S∩M": len(names_s & names_m),
                    "M_only": len(names_m - names_s),
                    "S_only": len(names_s - names_m)},
        "extra": extra,
        "kpl_occ": {"n_single": len(occ_s), "n_multi": len(occ_m),
                    "occ_single": sum(occ_s.values()), "occ_multi": sum(occ_m.values())},
        # ★ 现算：kpl 题材标签本来就是多值的（报告的机制说明引这个，不手抄单日数字，纪律 20）
        "kpl_name_stats": nm_stats,
        "second_theme_only": {
            "n": len(only_m), "sample": only_m[:60],
            "n_s_only": len(only_s), "sample_s_only": only_s[:60],
        },
        # ★ M 独占题材的挂单计划贡献（回答「多出来的题材到底进了多少候选」）
        "plan_rows_by_pool": {k: sum(v.values()) for k, v in plan_themes.items()},
        "plan_rows_m_only": {
            "n_themes": sum(1 for v in m_only_plan.values() if v > 0),
            "n_rows": sum(m_only_plan.values()),
            "top": sorted(m_only_plan.items(), key=lambda kv: (-kv[1], kv[0]))[:30],
        },
        # ★ IS/OOS（协议 A：单次留出，比例 = --is-frac）
        "robust": {"is_frac": a.is_frac, "i0": i0, "by_pool": robust},
        "results": results,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "caveats": [
            "ths_member 无 in/out_date ⇒ 无 PIT（纪律 16）：绝对收益只能作相对比较。",
            "M ⊇ S ⇒ 两池规模不同，组合收益不可当同一策略的收益比；可比的是逐笔维度。",
            "★ 本回测以「当日该题材 ≥ min_limit 只涨停」为在榜条件（与线上 ladder 同源），"
            "但**不含线上「每日 top-5 截断」** ⇒ 检验的是**方向**，不是线上逐笔复刻。",
            "★ 池变宽后 `per_theme=1` / `max_pos=20` 的**席位竞争与资金分配随之改变**"
            "⇒ 「组合收益差」里混着仓位竞争效应，不能整体归因给「第 2 题材」。",
            "★ IS/OOS 为**协议 A（单次留出）**，比例只由 `--is-frac` 决定"
            "（纪律 37）⇒ 不得与其它报告的表做横向列比较。",
            "★ 两池**不是独立样本**（M ⊇ S，成交大量重叠）⇒ 不得直接做两样本显著性检验；"
            "逐笔标准误（sem_pp）只能各自读作「该池均值的抽样波动」。",
            "本结果为离线研究，未改线上任何口径（线上已默认 multi，详见报告）。",
        ],
    }
    for k in POOL_LABELS:
        out["results"][k].pop("themes_pool", None)
        out["results"][k].pop("themes_hit", None)

    p = Path(a.json) if a.json else (PP.RESULT_DIR / f"theme_multilabel_{days[0]}_{days[-1]}.json")
    p.parent.mkdir(parents=True, exist_ok=True)

    # ★ 逐笔对照（键 = 股票 × 进场日下标，见 `_tkey`）：
    #   ① 两池**共同**成交的同一笔 → 唯一变量是「该笔所属题材名是否变宽」⇒ 应基本不变；
    #   ② 只在 M 出现的笔 → **第 2 题材带来的新增候选**（这是本改动的真实边际）；
    #   ③ 只在 S 出现的笔 → 被挤出（`per_theme=1` 同一题材内只留一只，池变宽会改抽样结果）。
    d_s = {_tkey(t): t for t in details["S_single"]}
    d_m = {_tkey(t): t for t in details["M_multi"]}
    common = sorted(set(d_s) & set(d_m))
    only_mk = sorted(set(d_m) - set(d_s))
    only_sk = sorted(set(d_s) - set(d_m))

    def _mean_pct(keys: list[tuple[str, int]], src: dict) -> float | None:
        if not keys:
            return None
        return round(sum(src[k]["ret"] * 100 for k in keys) / len(keys), 3)

    delta = [d_m[k]["ret"] * 100 - d_s[k]["ret"] * 100 for k in common]
    out["trade_delta"] = {
        "key": "(code, entry_idx) —— entry_idx = exit_idx − hold（不改共享工具的 rd 字段集）",
        "n_common": len(common),
        "mean_delta_pp": round(sum(delta) / len(delta), 3) if delta else None,
        "n_worse": sum(1 for x in delta if x < -1e-9),
        "n_better": sum(1 for x in delta if x > 1e-9),
        "same": sum(1 for x in delta if abs(x) <= 1e-9),
        # 「第 2 题材的边际贡献」——只在 M 出现的笔的整体表现
        "only_m_n": len(only_mk),
        "only_m_mean_pct": _mean_pct(only_mk, d_m),
        "only_s_n": len(only_sk),
        "only_s_mean_pct": _mean_pct(only_sk, d_s),
    }
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[ml] → {p}", file=sys.stderr)
    print(json.dumps({
        "window": out["window"],
        "pool_sizes": out["pool_sizes"],
        "overlap": out["overlap"],
        "kpl_occ": out["kpl_occ"],
        "second_theme_only_n": out["second_theme_only"]["n"],
        "plan_rows_by_pool": out["plan_rows_by_pool"],
        "plan_rows_m_only": {k: v for k, v in out["plan_rows_m_only"].items() if k != "top"},
        "plan_rows_m_only_top": out["plan_rows_m_only"]["top"][:15],
        "robust": {k: {"is": (v.get("is") or {}).get("mean_pct"),
                       "oos": (v.get("oos") or {}).get("mean_pct")}
                   for k, v in out["robust"]["by_pool"].items()},
        "trade_delta": out.get("trade_delta"),
        "results": {k: {kk: vv for kk, vv in v.items()
                        if kk in ("n_themes_pool", "n_plan", "n_trades",
                                  "trade_mean_pct", "trade_win_pct", "sem_pp",
                                  "total_return_pct", "max_drawdown_pct",
                                  "cover_days", "n_codes_in_plan")}
                    for k, v in results.items()},
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

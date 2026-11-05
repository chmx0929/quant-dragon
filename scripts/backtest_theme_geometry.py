#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材池**几何**敏感性扫描（离线研究，**不改线上**）。

回答的问题
----------
上一轮 A/B 发现「宽泛大概念（现状池 A）> 窄题材 / 全库」（`FINDINGS.md §K`）。
但那只是**一个点 vs 两个点**。本轮要回答的是**参数曲面**问题：

1. 这个优势是 **成分数区间**（`count_lo` / `count_hi`）带来的，还是 **题材数**（`topN`）带来的？
2. 现状默认 `(lo=20, hi=200, N=40)` 是坐在一片**平台**上，还是一个**尖峰**？
3. 若换一组参数，差异是否**超出噪声**（≈180 笔成交时单笔均值的标准误约 2 个百分点）。

方法（★ 关键：一次建 plan，多次切片）
--------------------------------------
`build_plans` 对**每个题材独立**做 `stable_sample(sorted(ok), per_theme)`，且返回的每条计划
都带 `theme` 字段 ⇒ **任意题材子集 = 按 `theme` 过滤 plan**，与「用该子集单独建 plan」等价。
于是 54 个配置只需 **1 次 plan 构建 + 54 次 `simulate`**（simulate 很便宜）。

★ 这个等价性**必须被证伪性检验**：把子集取成 `(20,200,40)`，用**同一份成分数据**「单独建一次 plan」
再跑一次 simulate，两者必须**逐位一致**。不一致 ⇒ 切片法不成立 ⇒ **整个扫描作废**（退出码 1）。
⚠️ 不可拿 `theme_source_ab.json` 记录的池 A 当锚：那份基线读的是 `portfolio_themes_40.pkl`
（写入日 2026-09-30）的**旧成分快照**，与今日 `ths_member` 不同（无 PIT，纪律 16）⇒ 差的是数据而不是方法。
故本脚本把「记录基线 vs 重算」单独记为 `vintage`，**不**作为方法校验的判据。

必读警告（写进报告，不得省略）
------------------------------
1. **无 PIT**（`ths_member` 无 in/out_date，纪律 16）⇒ **绝对收益只能作相对比较**。
2. 不同配置**池规模差异巨大** ⇒ **组合收益不可直接比**；可比的是**逐笔维度**。
3. 网格是**在同一段历史上搜 54 个点** ⇒ 存在**多重比较**偏差，选出的「最优」必然乐观。
   因此本脚本同时输出 **IS/OOS 切分**与**边际效应**，而不是只报最好的一头（纪律 18）。
4. 本脚本**只读**线上产物；新增产物只落 `data/backtest/` 与 `reports/`。
"""
from __future__ import annotations

import argparse
import json
import pickle
import statistics
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scripts.backtest_ab_tx as TX            # noqa: E402
import scripts.backtest_orderflow as OF        # noqa: E402
import scripts.backtest_plan_portfolio as PP   # noqa: E402
from config.settings import MAIN_BOARD_PREFIX, resolve_trade_date  # noqa: E402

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

#: 与池 A / 池 C 一致的成分过滤：主板成分 >= 10 只才进池
MIN_MB = 10
#: 宇宙下界 = 扫描网格里最小的 count_lo（保证任何配置都是宇宙的子集）
UNIV_MIN_COUNT = 20
#: 宇宙上限（防止全表题材过多导致 plan 构建过慢）；实测 count>=20 的 885/886 概念共 372 个
UNIV_MAX_THEMES = 500
#: 「无上限」的哨兵值
NO_CAP = 10 ** 9

#: 扫描网格
GRID_LO = (20, 50, 100)
GRID_HI = (200, 500, NO_CAP)
GRID_N = (10, 20, 40, 80, 200, NO_CAP)

#: 现状默认（= 池 A = theme_source_ab.json 的基线）
BASE = {"lo": 20, "hi": 200, "n": 40}

#: 绝对下限：单笔均值的差 < 该值（百分点）直接视为不可区分
NOISE_PP = 0.5
#: ★ 主判据：单笔均值相对默认的差 必须 ≥ `Z_MIN` × **合并标准误**，才算「候选改进」。
#  用 0.5 pp 这种绝对值当判据是**假闸门** —— 实测单笔标准误约 1.7 pp，0.5 pp 形同虚设。
Z_MIN = 1.0


def _mb(codes) -> set[str]:
    """只保留主板。"""
    return {c for c in codes if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}


# ============================================================ 宇宙：题材清单 + 成分
def load_universe_themes(pro) -> list[tuple[str, str, int]]:
    """**逐字复刻** `TX.pick_themes` 的筛选与排序，只把门槛放宽到宇宙级。

    复刻要点（不可改）：
      - `type == 'N'`（官方类型字段，不是自创段位）
      - `ts_code[:3] ∈ {885,886,881,884}`
      - 排序 key = `-count`，**稳定排序** ⇒ 并列时保持 `ths_index` 原表顺序
    差异仅：`count` 下界放宽到 `UNIV_MIN_COUNT`、上界与题材数上界放宽到无穷。
    """
    df = pro.ths_index()
    if df is None or not len(df):
        return []
    df = df.copy()
    if "type" in df.columns:
        df = df[df["type"].astype(str) == "N"]
    concept = df[df["ts_code"].astype(str).str[:3].isin(["885", "886", "881", "884"])]
    out: list[tuple[str, str, int]] = []
    for _, r in concept.iterrows():
        n = int(r.get("count") or 0)
        if n >= UNIV_MIN_COUNT:
            out.append((str(r["ts_code"]), str(r["name"]), n))
    out.sort(key=lambda x: -x[2])                 # ★ 稳定排序，与 pick_themes 同
    return out[:UNIV_MAX_THEMES]


def load_universe_members(pro, themes, days_tag: str) -> dict[str, set]:
    """宇宙题材的主板成分（磁盘缓存，避免每次重扫重打 300+ 次接口）。"""
    f = PP.CACHE_DIR / f"geo_univ_members_{UNIV_MIN_COUNT}_{UNIV_MAX_THEMES}_{days_tag}.pkl"
    if f.exists():
        try:
            with f.open("rb") as fh:
                d = pickle.load(fh)
            if d:
                print(f"[geo] 命中宇宙成分缓存（{len(d)} 个题材）{f.name}", file=sys.stderr)
                return d
        except Exception as e:  # noqa: BLE001
            print(f"[geo] 宇宙成分缓存损坏（按未命中处理）{f.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
    mcache: dict[str, set] = {}
    out: dict[str, set] = {}
    for i, (code, name, _n) in enumerate(themes):
        s = _mb(TX.members_of(pro, code, mcache))
        if len(s) >= MIN_MB:
            out[name] = s
        if (i + 1) % 100 == 0:
            print(f"[geo] 宇宙成分已拉 {i + 1}/{len(themes)}", file=sys.stderr)
    from quant.backtest import cache as BC
    BC.dump_pickle(f, out, tag="geo")
    return out


def subset_pool(themes, members, lo: int, hi: int, n: int) -> dict[str, set]:
    """按 (lo, hi, topN) 取子集 —— 与 `load_themes_cached` 的取法逐字一致。

    ⚠️ 顺序不可改：先按 count 区间筛 → 再取前 N → 最后才丢掉「主板成分 < MIN_MB」的题材。
    """
    sel = [(c, nm, cnt) for (c, nm, cnt) in themes if lo <= cnt <= hi][:n]
    return {nm: members[nm] for (_c, nm, _cnt) in sel if nm in members}


# ============================================================ 回测
def run_sim(label: str, names: set, plan: dict, days, mkt, hist, regime,
            base_names: set | None = None) -> dict:
    sub = {i: [e for e in v if e["theme"] in names] for i, v in plan.items()}
    sub = {i: v for i, v in sub.items() if v}
    cfg = {"source": "B2", "per_theme": PER_THEME,
           "allowed_regimes": ("up", "down", "range", "unknown"),
           "max_hold": PP.MAX_HOLD, "init_cash": PP.INIT_CASH,
           "max_pos": MAX_POS, "label": label, "record_detail": True}
    r = PP.simulate(cfg, days, mkt, hist, sub, regime)
    tr = r.get("trades", [])
    rets = [t["ret"] * 100 for t in tr]
    n = len(rets)
    sd = statistics.stdev(rets) if n > 1 else 0.0
    sem = sd / (n ** 0.5) if n else 0.0
    keep = {k: v for k, v in r.items() if k not in ("equity_curve", "trades")}
    keep.update({"n_themes_pool": len(names), "n_themes_in_plan": len(sub and
                 {e["theme"] for v in sub.values() for e in v}),
                 "sem_pp": round(sem, 3), "trades_sd": round(sd, 3)})
    return keep


# ============================================================ 主流程
def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="题材池几何敏感性（离线）")
    ap.add_argument("--start", default="20240102",
                    help="研究窗口起点（固定研究参数，见 selftest 豁免清单）")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日（纪律 13，不硬编码）")
    ap.add_argument("--is-frac", type=float, default=0.6,
                    help="IS/OOS 切分比例（前 60%% 为 IS）")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    a.end, _src = resolve_trade_date(a.end)                    # ★ 纪律 13
    print(f"[geo] 基准日 {a.end}（{_src}）", file=sys.stderr)

    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=a.end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    if not days:
        print("[geo] 无行情数据，退出", file=sys.stderr)
        return 2
    regime = TX.market_regime(pro, days)
    print(f"[geo] 窗口 {days[0]} ~ {days[-1]}（{len(days)} 个交易日）", file=sys.stderr)

    # ---------- 宇宙 ----------
    themes = load_universe_themes(pro)
    print(f"[geo] 宇宙题材 {len(themes)} 个（type=N ∧ 段位885/886/881/884 ∧ count>={UNIV_MIN_COUNT}）",
          file=sys.stderr)
    members = load_universe_members(pro, themes, f"{days[0]}_{days[-1]}")
    print(f"[geo] 宇宙有效题材 {len(members)} 个（主板成分 >= {MIN_MB}）", file=sys.stderr)

    all_codes: set[str] = set().union(*members.values()) if members else set()
    print(f"[geo] 宇宙成分并集 {len(all_codes)} 只，构建历史…", file=sys.stderr)
    hist = OF.build_hist_ohlc(mkt, days, all_codes)

    # ---------- 一次建 plan（宇宙口径）----------
    plan = PP.build_plans(days, mkt, lims, members, hist,
                          per_theme=PER_THEME, min_limit=MIN_LIMIT,
                          theme_sig="geo_univ", tp_mult=TP_MULT, stop_mult=STOP_MULT)
    n_plan_total = sum(len(v) for v in plan.values())
    print(f"[geo] 宇宙 plan {n_plan_total} 条，覆盖 {len(plan)} 个信号日", file=sys.stderr)

    # ---------- ★ 可证伪性校验（方法级）：切片 plan vs **同一子集单独建** plan ----------
    #  ⚠️ 不可拿 theme_source_ab.json 记录的池 A 当锚 —— 那份基线用的是
    #  `portfolio_themes_40.pkl`（写入日 2026-09-30）里的**旧成分快照**，
    #  与今天 ths_member 的返回不同（无 PIT，纪律 16）。方法校验必须同数据同口径。
    base_pool = subset_pool(themes, members, BASE["lo"], BASE["hi"], BASE["n"])
    base_names = set(base_pool)
    base_members = dict(base_pool)          # ★ 必须保留有序（并发上限下计划顺序影响成交）
    b = run_sim("baseline_A", base_names, plan, days, mkt, hist, regime)
    plan_base = PP.build_plans(days, mkt, lims, base_members, hist,
                               per_theme=PER_THEME, min_limit=MIN_LIMIT,
                               theme_sig="geo_reproA", tp_mult=TP_MULT, stop_mult=STOP_MULT)
    b2 = run_sim("reproA_own", base_names, plan_base, days, mkt, hist, regime)

    KEYS = ("n_themes_pool", "n_trades", "trade_mean_pct", "trade_win_pct",
            "total_return_pct", "trade_median_pct", "hold_mean_days")
    repro = {"sliced": {k: b.get(k) for k in KEYS},
             "own_plan": {k: b2.get(k) for k in KEYS}}
    ok = all(repro["sliced"][k] == repro["own_plan"][k] for k in KEYS)
    repro["ok"] = bool(ok)
    print(f"[geo] ★ 切片法校验 {'PASS' if ok else 'FAIL'}（切片 vs 单独建 plan，同数据）："
          f"sliced={repro['sliced']} own={repro['own_plan']}", file=sys.stderr)
    if not ok:
        print("[geo] 切片法不成立 ⇒ 整个扫描作废，退出码 1", file=sys.stderr)
        return 1

    # ---------- 数据 vintage 说明（不是方法问题，但必须交代）----------
    vintage = {}
    tf = PP.CACHE_DIR / "portfolio_themes_40.pkl"
    refp = PP.RESULT_DIR / "theme_source_ab.json"
    if tf.exists():
        vintage["pool_A_cache_mtime"] = datetime.fromtimestamp(
            tf.stat().st_mtime).isoformat(timespec="seconds")
    if refp.exists():
        try:
            rj = json.load(open(refp, encoding="utf-8"))
            ref = rj["results"].get("A_ths_top40") or {}
            vintage["recorded_A"] = {k: ref.get(k) for k in KEYS}
            vintage["sliced_A_same_method"] = repro["sliced"]
            vintage["delta_trades"] = (repro["sliced"]["n_trades"] or 0) - (ref.get("n_trades") or 0)
            vintage["delta_mean_pp"] = round((repro["sliced"]["trade_mean_pct"] or 0)
                                             - (ref.get("trade_mean_pct") or 0), 3)
            print(f"[geo] 数据 vintage：池 A 缓存写入于 {vintage.get('pool_A_cache_mtime')}；"
                  f"用今日成员重算 ⇒ 笔数 {vintage['delta_trades']:+d}、"
                  f"单笔均值 {vintage['delta_mean_pp']:+.3f} pp（差异来自成分快照漂移，非方法）",
                  file=sys.stderr)
        except Exception as e:  # noqa: BLE001
            print(f"[geo] 读参考基线失败：{e}", file=sys.stderr)

    # ---------- 网格扫描（全窗口）----------
    configs: list[dict] = []
    for lo in GRID_LO:
        for hi in GRID_HI:
            for nn in GRID_N:
                names = set(subset_pool(themes, members, lo, hi, nn))
                if not names:
                    continue
                r = run_sim(f"{lo}-{hi}-{nn}", names, plan, days, mkt, hist, regime)
                row = {"lo": lo, "hi": (None if hi == NO_CAP else hi),
                       "topN": (None if nn == NO_CAP else nn),
                       "n_themes": r.get("n_themes_pool"), "n_plan": r.get("n_plan"),
                       "n_trades": r.get("n_trades"),
                       "mean_pct": r.get("trade_mean_pct"),
                       "sem_pp": r.get("sem_pp"),
                       "median_pct": r.get("trade_median_pct"),
                       "win_pct": r.get("trade_win_pct"),
                       "geo_pct": r.get("trade_geo_pct"),
                       "hold_days": r.get("hold_mean_days"),
                       "total_return_pct": r.get("total_return_pct"),
                       "mdd_pct": r.get("max_drawdown_pct"),
                       "is_default": (lo == BASE["lo"] and hi == BASE["hi"]
                                      and nn == BASE["n"])}
                m, s = row["mean_pct"] or 0.0, row["sem_pp"] or 0.0
                row["z_vs_base"] = (round((m - (b["trade_mean_pct"] or 0.0))
                                          / ((s ** 2 + (b["sem_pp"] or 0) ** 2) ** 0.5 or 1), 2)
                                    if s else None)
                row["is_candidate"] = bool((row["z_vs_base"] or 0) >= Z_MIN
                                           and m - (b["trade_mean_pct"] or 0.0) > NOISE_PP)
                configs.append(row)
                print(f"[geo] lo{lo:>4} hi{str(row['hi']):>5} N{str(row['topN']):>5} "
                      f"池{row['n_themes']:>4} 交易{row['n_trades']:>4} "
                      f"单笔均{row['mean_pct']:+7.3f}±{row['sem_pp']:.2f} "
                      f"胜率{row['win_pct']:>5} 组合{row['total_return_pct']:+8.2f}%",
                      file=sys.stderr)

    # ---------- 边际效应（隔离三个维度）----------
    def _marg(key, val):
        v = None if val == NO_CAP else val          # ★ 与 row 里的存储口径对齐（无上限记为 None）
        rows = [c for c in configs if c[key] == v]
        return {"n_cfg": len(rows),
                "mean_of_means": round(statistics.mean([c["mean_pct"] for c in rows]), 3) if rows else None,
                "median_of_means": round(statistics.median([c["mean_pct"] for c in rows]), 3) if rows else None,
                "mean_win": round(statistics.mean([c["win_pct"] for c in rows]), 2) if rows else None,
                "mean_trades": round(statistics.mean([c["n_trades"] for c in rows]), 1) if rows else None}

    marginal = {
        "by_lo": {str(v): _marg("lo", v) for v in GRID_LO},
        "by_hi": {("全部" if v == NO_CAP else str(v)): _marg("hi", v) for v in GRID_HI},
        "by_topN": {("全部" if v == NO_CAP else str(v)): _marg("topN", v) for v in GRID_N},
    }

    # ---------- IS / OOS 稳健性 ----------
    i0 = int(round(len(days) * a.is_frac))
    sel_configs = sorted(configs, key=lambda c: -(c["mean_pct"] or 0))
    picked = [c for c in sel_configs if c["is_default"]] + sel_configs[:5]
    # 追加两个「小池」对照，用来展示小池是否同样在 OOS 塌陷（排除「只是池子大小」的解释）
    picked += [c for c in configs if (c["lo"], c["hi"], c["topN"]) in ((20, 200, 10), (20, 200, 20))]
    seen, uniq = set(), []
    for c in picked:
        k = (c["lo"], c["hi"], c["topN"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    robust: list[dict] = []
    for c in uniq:
        names = set(subset_pool(themes, members, c["lo"],
                                NO_CAP if c["hi"] is None else c["hi"],
                                NO_CAP if c["topN"] is None else c["topN"]))
        item = {"lo": c["lo"], "hi": c["hi"], "topN": c["topN"],
                "n_themes": c["n_themes"], "is_default": c["is_default"]}
        for tag, (x0, x1) in (("is", (0, i0)), ("oos", (i0, len(days)))):
            dw = days[x0:x1]
            if len(dw) < 40:
                item[tag] = None
                continue
            plan_w = {i - x0: v for i, v in plan.items() if x0 <= i < x1 and v}
            r = run_sim(f"{c['lo']}-{c['hi']}-{c['topN']}-{tag}", names,
                        plan_w, dw, mkt, hist, regime)
            item[tag] = {"days": len(dw), "n_trades": r.get("n_trades"),
                         "mean_pct": r.get("trade_mean_pct"),
                         "sem_pp": r.get("sem_pp"),
                         "win_pct": r.get("trade_win_pct"),
                         "total_return_pct": r.get("total_return_pct")}
        robust.append(item)
        print(f"[geo] 稳健 {item['lo']}-{item['hi']}-{item['topN']} "
              f"IS {item['is']['mean_pct']:+7.3f}±{item['is']['sem_pp']:.2f} "
              f"OOS {item['oos']['mean_pct']:+7.3f}±{item['oos']['sem_pp']:.2f}",
              file=sys.stderr)

    out = {
        "window": {"start": days[0], "end": days[-1], "n_days": len(days)},
        "geometry": {"tp_mult": TP_MULT, "stop_mult": STOP_MULT, "per_theme": PER_THEME,
                     "max_pos": MAX_POS, "min_limit": MIN_LIMIT, "min_mb": MIN_MB,
                     "max_hold": PP.MAX_HOLD},
        "universe": {"n_themes_raw": len(themes), "n_themes_valid": len(members),
                     "n_codes": len(all_codes), "n_plan": n_plan_total},
        "baseline": {"lo": BASE["lo"], "hi": BASE["hi"], "topN": BASE["n"],
                     "n_themes": b.get("n_themes_pool"), "n_trades": b.get("n_trades"),
                     "mean_pct": b.get("trade_mean_pct"), "sem_pp": b.get("sem_pp"),
                     "win_pct": b.get("trade_win_pct"),
                     "total_return_pct": b.get("total_return_pct"),
                     "mdd_pct": b.get("max_drawdown_pct")},
        "repro_check": repro,
        "vintage": vintage,
        "noise_pp": NOISE_PP,
        "z_min": Z_MIN,
        "configs": configs,
        "marginal": marginal,
        "robustness": robust,
        "is_frac": a.is_frac,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "caveats": [
            "ths_member 无 in/out_date ⇒ 无 PIT（纪律 16）：绝对收益只能作相对比较。",
            "同一段历史上搜 54 个点 ⇒ 多重比较偏差，『最优』必然乐观；故附 IS/OOS 与边际效应。",
            "不同配置池规模差异巨大 ⇒ 组合收益不可直接比；可比的是逐笔维度（mean ± SEM）。",
            "本结果为离线研究，未改线上任何口径。",
        ],
    }
    p = Path(a.json) if a.json else (PP.RESULT_DIR / f"theme_geometry_{days[0]}_{days[-1]}.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[geo] → {p}", file=sys.stderr)
    print(json.dumps({"window": out["window"], "universe": out["universe"],
                      "baseline": out["baseline"], "repro_check": out["repro_check"],
                      "marginal": marginal},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

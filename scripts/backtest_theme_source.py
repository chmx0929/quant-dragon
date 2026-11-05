#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材来源 A/B 回测（离线研究，**不改线上**）。

回答的问题
----------
把「题材池」从回测现状换成「线上式（kpl 题材标签）」或「同花顺概念全库」，
候选与收益差多少？ —— 这是「用同花顺题材体系优化系统」的前置证据。

三个题材池
----------
| 池 | 名称 | 构造 | 对应什么 |
|---|---|---|---|
| A | `ths_top40` | 同花顺概念中 `type=='N'` ∧ 段位∈{885,886,881,884} ∧ `count∈[20,200]`，按成分数降序取前 40 | **回测现状**（`backtest_ab_tx.pick_themes`） |
| B | `kpl_mapped` | 窗口内每日 `kpl_list` 的题材标签 → 用 `quant.ths_concept.resolve`（**A 股 + 新鲜度**）映射到同花顺指数 → 成分 | **线上口径**的离线复刻 |
| C | `ths_all` | 同花顺概念**全库**（`type=='N'` ∧ 段位∈{885,886} ∧ `count≥min-count`），按成分数降序取前 N | 「用同花顺体系」的正解候选 |

★ 必读警告（写进报告，不得省略）
--------------------------------
1. **无 PIT**（`ths_member` 无 in/out_date，纪律 16）⇒ **绝对收益只能作相对比较**。
2. 三池**规模差异巨大**（40 / N / M）⇒ **组合收益不可直接比**；
   可比的是**逐笔维度**（每笔平均收益 / 胜率 / 离场原因分布 / 覆盖天数）。
3. 本脚本**只读**，产物只落 `data/backtest/` 与 `reports/`，**不写任何线上产物**。
4. **策略冻结期已于 2026-10-13 经用户指示取消**（纪律 29）⇒ 本脚本仍**只读**：
   它是新增信息类工具，不修改选股规则 / 几何 / 池只数 / 题材阈值；
   ★ 但「取消冻结 ≠ 取消取证」——任何据此改动线上口径，仍须先回测证明正增量（纪律 17/18）。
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
import scripts.backtest_portfolio as PF        # noqa: E402
from config.settings import MAIN_BOARD_PREFIX, resolve_trade_date  # noqa: E402
from quant.backtest import cache as BC         # noqa: E402
from quant.ths_concept.catalog import load_catalog  # noqa: E402
from quant.ths_concept.resolve import resolve_theme  # noqa: E402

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

POOL_LABELS = ("A_ths_top40", "B_kpl_mapped", "C_ths_all")


def _mb(codes) -> set[str]:
    """只保留主板（与非 ST 无关 —— ST 过滤在成分来源侧各有口径）。"""
    return {c for c in codes if c.split(".")[0][:3] in MAIN_BOARD_PREFIX}


# ============================================================ 池 A：回测现状
def pool_ths_top40(pro, n: int = 40) -> dict[str, set]:
    return PF.load_themes_cached(pro, n)


# ============================================================ 池 B：线上式（kpl）
def load_kpl_themes(pro, days: list[str], min_days: int = 5) -> dict[str, int]:
    """窗口内每日 kpl 题材标签的出现次数（磁盘缓存）。"""
    f = TX.CACHE_DIR / f"kpl_themes_{days[0]}_{days[-1]}.pkl"
    if f.exists():
        try:
            with f.open("rb") as fh:
                d = pickle.load(fh)
            if d:
                print(f"[ts] 命中 kpl 题材缓存（{len(d)} 个题材）", file=sys.stderr)
                return d
        except Exception as e:  # noqa: BLE001
            print(f"[ts] kpl 题材缓存损坏（按未命中处理）{f.name}: "
                  f"{type(e).__name__}: {str(e)[:80]}", file=sys.stderr)
    cnt: collections.Counter = collections.Counter()
    for i, d in enumerate(days):
        try:
            df = pro.kpl_list(trade_date=d)
        except Exception as e:  # noqa: BLE001
            print(f"[ts] kpl {d} 失败 {type(e).__name__}: {str(e)[:60]}", file=sys.stderr)
            continue
        if df is None or not len(df) or "theme" not in df.columns:
            continue
        for t in df["theme"].dropna().astype(str):
            for x in t.replace("，", "、").replace(",", "、").split("、"):
                x = x.strip()
                if x:
                    cnt[x] += 1
        if (i + 1) % 100 == 0:
            print(f"[ts] kpl 已拉 {i + 1}/{len(days)} 天", file=sys.stderr)
    out = {k: int(v) for k, v in cnt.items() if int(v) >= min_days}
    BC.dump_pickle(f, out, tag="ts")
    return out


def build_kpl_pool(pro, theme_cnt: dict[str, int], probe_dates: list[str],
                   min_members: int = 3) -> tuple[dict[str, set], list[dict], dict[str, str]]:
    """kpl 题材名 → 同花顺指数（A 股 + 新鲜度）→ 主板成分。

    probe_dates：按「由新到旧」依次尝试解析（应对指数停更）。
    返回 (pools, rejected, name→ths_code 映射)。
    """
    cat = load_catalog(pro, market="A")
    mcache: dict[str, set] = {}
    out: dict[str, set] = {}
    rej: list[dict] = []
    mapping: dict[str, str] = {}
    for name in sorted(theme_cnt, key=lambda n: (-theme_cnt[n], n)):
        res = None
        for pd in probe_dates:
            res = resolve_theme(pro, name, pd, catalog=cat)
            if res.ok:
                break
        if res is None or not res.ok:
            rej.append({"theme": name, "days": theme_cnt[name],
                        "reason": (res.reason if res else "解析未执行")})
            continue
        s = _mb(TX.members_of(pro, res.ths_code, mcache))
        if len(s) < min_members:
            rej.append({"theme": name, "days": theme_cnt[name],
                        "reason": f"主板成分仅 {len(s)} 只（< {min_members}）"})
            continue
        out[name] = s
        mapping[name] = res.ths_code
    return out, rej, mapping


# ============================================================ 池 C：同花顺全库
def pool_ths_all(pro, min_count: int = 20, max_themes: int = 300,
                 min_members: int = 10) -> dict[str, set]:
    df = pro.ths_index()
    if df is None or not len(df):
        return {}
    df = df.copy()
    for c in ("ts_code", "name", "type", "exchange"):
        if c not in df.columns:
            raise ValueError(f"ths_index 缺列 {c}（列={list(df.columns)}）")
        df[c] = df[c].astype(str)
    df["count"] = df["count"].fillna(0).astype(float)
    sel = df[(df["type"] == "N") & (df["exchange"] == "A")
             & (df["ts_code"].str[:3].isin(["885", "886"]))
             & (df["count"] >= min_count)]
    sel = sel.sort_values(["count", "ts_code"], ascending=[False, True])
    mcache: dict[str, set] = {}
    out: dict[str, set] = {}
    for _, r in sel.head(max_themes).iterrows():
        s = _mb(TX.members_of(pro, r["ts_code"], mcache))
        if len(s) >= min_members:
            out[r["name"]] = s
    return out


# ============================================================ 回测
def run_one(label: str, members: dict[str, set], days, mkt, lims, hist, regime) -> dict:
    plan = PP.build_plans(days, mkt, lims, members, hist,
                          per_theme=PER_THEME, min_limit=MIN_LIMIT,
                          theme_sig=label, tp_mult=TP_MULT, stop_mult=STOP_MULT)
    cfg = {"source": "B2", "per_theme": PER_THEME,
           "allowed_regimes": ("up", "down", "range", "unknown"),
           "max_hold": PP.MAX_HOLD, "init_cash": PP.INIT_CASH,
           "max_pos": MAX_POS, "label": label,
           # ★ 只影响返回值（附逐笔明细），不改变成交行为（纪律 42 的同一开关）
           "record_detail": True}
    r = PP.simulate(cfg, days, mkt, hist, plan, regime)
    n_plan = sum(len(v) for v in plan.values())
    cover_days = len(plan)
    themes_hit = sorted({p["theme"] for v in plan.values() for p in v})
    plan_codes = sorted({p["code"] for v in plan.values() for p in v})

    # ---------- 归因：这些标的的规模画像（检验「是否只是选到了大盘票」） ----------
    last = days[-1]
    def _mv(code):
        row = mkt.get(last, {}).get(code)
        v = (row or {}).get("circ_mv")
        return (float(v) / 1e4) if v else None      # 万元 → 亿元

    mvs = sorted(x for x in (_mv(c) for c in plan_codes) if x)
    def _q(f):
        if not mvs:
            return None
        return round(mvs[min(len(mvs) - 1, max(0, int(round(f * (len(mvs) - 1)))))], 1)

    tr = r.get("trades", [])
    pairs = [(m, t["ret"] * 100) for m, t in ((_mv(t["code"]), t) for t in tr) if m]
    if pairs:
        med = sorted(m for m, _ in pairs)[len(pairs) // 2]
        sm = [v for m, v in pairs if m <= med]
        bg = [v for m, v in pairs if m > med]
        layer = {"n": len(pairs), "split_mv_yi": round(med, 1),
                 "small_n": len(sm), "small_mean_pct": round(sum(sm) / len(sm), 3) if sm else None,
                 "big_n": len(bg), "big_mean_pct": round(sum(bg) / len(bg), 3) if bg else None}
    else:
        layer = {}

    keep = {k: v for k, v in r.items() if k not in ("equity_curve", "trades")}
    keep.update({"n_themes_pool": len(members), "n_plan": n_plan,
                 "cover_days": cover_days, "n_themes_hit": len(themes_hit),
                 "n_codes_in_plan": len(plan_codes),
                 "plan_mv_yi": {"p25": _q(0.25), "p50": _q(0.50), "p75": _q(0.75),
                                "n": len(mvs)},
                 "trade_layer": layer,
                 "themes_hit": themes_hit[:60]})
    print(f"[ts] {label:<14} 池{len(members):>4}题材 plan{n_plan:>5}条 "
          f"覆盖{cover_days:>4}天 交易{r.get('n_trades', 0):>5} "
          f"单笔均{r.get('trade_mean_pct', 0):+6.3f}% 胜率{r.get('trade_win_pct', 0):5.1f}% "
          f"组合{r.get('total_return_pct', 0):+8.2f}% | plan票中位市值 {_q(0.5)}亿 "
          f"| 小盘摊{layer.get('small_mean_pct')} 大盘摊{layer.get('big_mean_pct')}",
          file=sys.stderr)
    return keep


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="题材来源 A/B 回测（离线）")
    ap.add_argument("--start", default="20240102",
                    help="研究窗口起点（固定研究参数，见 selftest 豁免清单）")
    ap.add_argument("--end", default=None,
                    help="YYYYMMDD；不传则取最近已完成交易日（纪律 13，不硬编码）")
    ap.add_argument("--min-kpl-days", type=int, default=5,
                    help="kpl 题材名至少出现多少天才有资格进池 B")
    ap.add_argument("--min-count", type=int, default=20,
                    help="池 C 的成分数下限")
    ap.add_argument("--max-themes", type=int, default=300,
                    help="池 C 的题材数上限（控制接口调用量）")
    ap.add_argument("--json", default=None)
    a = ap.parse_args()
    # ★ 纪律 13：--end 动态解析（绝不硬编码「当前时点」字段）
    a.end, _end_src = resolve_trade_date(a.end)
    print(f"[ts] 基准日 {a.end}（{_end_src}）", file=sys.stderr)

    pro = TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date=a.start, end_date=a.end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    print(f"[ts] 窗口 {days[0]} ~ {days[-1]}（{len(days)} 个交易日）", file=sys.stderr)

    mkt = TX.load_market(pro, days)
    lims = TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    if not days:
        print("[ts] 无行情数据，退出", file=sys.stderr)
        return 2
    regime = TX.market_regime(pro, days)

    # ---------- 构造三池 ----------
    pools: dict[str, dict[str, set]] = {}
    extra: dict[str, object] = {}

    pools["A_ths_top40"] = pool_ths_top40(pro, 40)
    print(f"[ts] 池 A（现状）{len(pools['A_ths_top40'])} 个题材", file=sys.stderr)

    kcnt = load_kpl_themes(pro, days, a.min_kpl_days)
    probe = list(reversed(days[-3:]))
    pool_b, rej_b, map_b = build_kpl_pool(pro, kcnt, probe)
    pools["B_kpl_mapped"] = pool_b
    extra["kpl"] = {"n_names": len(kcnt), "n_mapped": len(pool_b),
                    "n_rejected": len(rej_b), "rejected": rej_b[:80],
                    "mapping": map_b}
    print(f"[ts] 池 B（kpl 映射）{len(pool_b)} 个题材（{len(rej_b)} 个未通过）",
          file=sys.stderr)

    pools["C_ths_all"] = pool_ths_all(pro, a.min_count, a.max_themes)
    print(f"[ts] 池 C（同花顺全库）{len(pools['C_ths_all'])} 个题材", file=sys.stderr)

    # ---------- 共用数据面 ----------
    all_codes: set[str] = set()
    for m in pools.values():
        all_codes |= set().union(*m.values()) if m else set()
    print(f"[ts] 三池成分并集 {len(all_codes)} 只，构建历史…", file=sys.stderr)
    hist = OF.build_hist_ohlc(mkt, days, all_codes)

    # ---------- 逐池回测 ----------
    results: dict[str, dict] = {}
    for label in POOL_LABELS:
        results[label] = run_one(label, pools[label], days, mkt, lims, hist, regime)

    # ---------- 池对照 ----------
    names = {k: set(v) for k, v in pools.items()}
    overlap = {
        "A∩B": len(names["A_ths_top40"] & names["B_kpl_mapped"]),
        "A∩C": len(names["A_ths_top40"] & names["C_ths_all"]),
        "B∩C": len(names["B_kpl_mapped"] & names["C_ths_all"]),
        "A∩B∩C": len(names["A_ths_top40"] & names["B_kpl_mapped"] & names["C_ths_all"]),
    }
    for k, v in names.items():
        results[k]["themes_pool"] = sorted(v)[:120]

    out = {
        "window": {"start": days[0], "end": days[-1], "n_days": len(days)},
        "geometry": {"tp_mult": TP_MULT, "stop_mult": STOP_MULT,
                     "per_theme": PER_THEME, "max_pos": MAX_POS, "min_limit": MIN_LIMIT},
        "pool_sizes": {k: len(v) for k, v in names.items()},
        "overlap": overlap,
        "kpl": extra["kpl"],
        "results": results,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "caveats": [
            "ths_member 无 in/out_date ⇒ 无 PIT（纪律 16）：绝对收益只能作相对比较。",
            "三池规模差异巨大 ⇒ 组合收益不可直接比；可比的是逐笔维度。",
            "本结果为离线研究，未改线上任何口径。",
        ],
    }
    p = Path(a.json) if a.json else (PP.RESULT_DIR / f"theme_source_ab_{days[0]}_{days[-1]}.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[ts] → {p}", file=sys.stderr)
    print(json.dumps({"window": out["window"], "pool_sizes": out["pool_sizes"],
                      "overlap": out["overlap"],
                      "kpl": {k: v for k, v in out["kpl"].items() if k != "rejected"},
                      "results": {k: {kk: vv for kk, vv in v.items()
                                      if kk not in ("themes_hit", "themes_pool")}
                                  for k, v in results.items()}},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

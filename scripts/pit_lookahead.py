# -*- coding: utf-8 -*-
"""严格同池对照：只把「成分时点」从当前快照换成 PIT，量化前视值多少收益。

背景
----
`ths_member` 无历史成分 ⇒ 直接比较「THS 当前快照」与「THS PIT 成分」做不到。
但申万 `index_member` 带 in_date/out_date，可以构造**同一套行业分组**的两个版本：
  - current_group：用今天的行业成分（is_new='Y'）看所有历史日期 → 含前视
  - pit_group    ：按日过滤 in_date <= T < out_date          → 严格 PIT
两者共用同一批候选、同一模型分数、同一撮合、同一折段，**唯一变量是成分时点**，
因此差值就是「成分快照前视」的边际贡献，而不是「换池」带来的混杂差异。

选股复刻生产的「每题材 1 只 → 全局排序取第 1 名」两段式：
  - 组内用贴近 MA20 + 低 ATR 近似 calm selector（与全局排序键不同，约束才有效）；
  - 全局用 Ridge 预测 T+3 相对上证超额排序，只推 1 只。
  ★ 这是研究近似，不是生产逐字段复刻；生产用 selector_mode="small" 取票。

运行：python scripts/pit_lookahead.py
"""
from __future__ import annotations

import argparse
import json
import pickle
import statistics
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import scripts.backtest_plan_portfolio as B
# ★ 2026-11-14：机构式 B 已于 11-08 整体移到 research/institutional/（scripts/ 下已无此文件，
#   旧写法 import 阶段即 ImportError）。按路径导入，不改包结构。
sys.path.insert(0, str(ROOT / "research" / "institutional"))
import institutional_model as IM  # noqa: E402
import scripts.pit_members as PM
from quant.backtest.short_horizon import ShortConfig, simulate

PANEL_CACHE = ROOT / "data" / "backtest" / "cache" / "pit_lookahead_panel.pkl"


def _panel(days, mkt, lims, meta, aux, idxmap, regime, refresh=False):
    if PANEL_CACHE.exists() and not refresh:
        d = pickle.loads(PANEL_CACHE.read_bytes())
        if d.get("n_days") == len(days) and d.get("n_rows"):
            print(f"[panel] 命中缓存 {PANEL_CACHE.name}（{d['n_rows']} 候选）", flush=True)
            return d["rows"]
    rows = IM._build(days, mkt, lims, meta, aux, idxmap, regime,
                     IM.FEATURES_BASE, False)
    PANEL_CACHE.write_bytes(pickle.dumps({"n_days": len(days),
                                          "n_rows": sum(len(v) for v in rows.values()),
                                          "rows": rows}))
    PANEL_CACHE.with_suffix(".pkl.vintage").write_text(
        f"base24/{len(days)}days", encoding="utf-8")
    return rows


def _rank(vals):
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i])
    out = [0.0] * n
    for pos, i in enumerate(order):
        out[i] = pos / (n - 1) if n > 1 else 0.5
    return out


def _group_pick(rows, day_groups, scores):
    """两段式：每组留 1 只（贴近MA20+低ATR），再全局按模型分取 Top1。

    day_groups 为空表示「不分组」对照组：直接取全局分数最高者。
    """
    if not day_groups:
        return max(range(len(rows)), key=lambda i: (scores[i], -i))
    groups = defaultdict(list)
    ungrouped = []
    for i, r in enumerate(rows):
        g = day_groups.get(r["code"])
        (groups[g].append(i) if g is not None else ungrouped.append(i))
    if not groups:
        return max(range(len(rows)), key=lambda i: (scores[i], -i))
    keep = []
    for g, idxs in groups.items():
        ma, atr = _rank([rows[i]["ma20_abs"] for i in idxs]), _rank([rows[i]["atr_pct"] for i in idxs])
        j = min(range(len(idxs)), key=lambda t: (ma[t] + atr[t], rows[idxs[t]]["code"]))
        keep.append(idxs[j])
    if ungrouped:
        keep.extend(ungrouped)   # 无行业归属的候选仍可参与全局排序，两组口径一致
    return max(keep, key=lambda i: (scores[i], -i))


def _signals(rows, keys, scores, group_fn, skip_range=False):
    sig = {}
    for k in keys:
        rr = rows[k]
        if skip_range and not rr[0]["regime_up"] and not rr[0]["regime_down"]:
            continue
        day = rr[0]["signal_date"]
        i = _group_pick(rr, group_fn(day), scores[k])
        if i is None:
            continue
        r = rr[i]
        sig[k] = [{"code": r["code"], "theme": "PIT对照", "signal_date": day,
                   "amount_yuan": r["amount_yuan"]}]
    return sig


def _report(name, days, mkt, sig, rows):
    out = simulate(days, mkt, sig, ShortConfig(hold_days=3, capital=1_000_000,
                                               max_positions=3, per_theme=3))
    ex = [r["excess"] for k, ss in sig.items() for r in rows[k] if r["code"] == ss[0]["code"]]
    return {"name": name, "n": out["n_trades"], "n_signals": len(sig),
            "win": out["win_pct"], "mean": out["mean_trade_pct"],
            "total": round(out["return_pct"], 2), "mdd": round(out["max_drawdown_pct"], 2),
            "excess": round(statistics.fmean(ex) * 100, 3) if ex else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--level", choices=("L1", "L2"), default="L1")
    ap.add_argument("--refresh-panel", action="store_true")
    a = ap.parse_args()

    end, _ = B.resolve_trade_date(None)
    pro = B.TX._pro()
    cal = pro.trade_cal(exchange="SSE", start_date="20240102", end_date=end)
    days = sorted(str(d) for d in cal[cal["is_open"] == 1]["cal_date"])
    mkt = B.TX.load_market(pro, days)
    lims = B.TX.load_limits(pro, days)
    days = [d for d in days if d in mkt]
    meta = IM._meta(pro)
    aux = IM._load_aux()
    idx = pro.index_daily(ts_code="000001.SH", start_date=days[0], end_date=days[-1]).sort_values("trade_date")
    idxmap = {str(r["trade_date"]): r for _, r in idx.iterrows()}
    regime = B.TX.market_regime(pro, days)
    rows = _panel(days, mkt, lims, meta, aux, idxmap, regime, a.refresh_panel)
    print(f"[panel] {len(rows)} 信号日 / {sum(len(v) for v in rows.values())} 候选", flush=True)

    sw = PM.load(a.level, pro)
    cur = PM.current(sw)
    cur_map = {c: g for g, s in cur.items() for c in s}
    pit_cache = {}

    def pit_map(day):
        if day not in pit_cache:
            pit_cache[day] = {c: g for g, s in PM.members_on(sw, day).items() for c in s}
        return pit_cache[day]

    # 前视规模（不含回测，纯集合统计）
    probes = [days[0], days[len(days) // 4], days[len(days) // 2],
              days[3 * len(days) // 4], days[-1]]
    la = PM.lookahead_stats(sw, probes)

    import numpy as np
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    folds = [("2025H1", "20241231", "20250101", "20250630"),
             ("2025H2", "20250630", "20250701", "20251231"),
             ("2026", "20251231", "20260101", "20261231")]
    features = IM.FEATURES_BASE
    scores, keys = {}, []
    for fname, tr_end, te_start, te_end in folds:
        train = [k for k in rows if days[k] <= tr_end and days[k + 3] < te_start]
        test = [k for k in rows if te_start <= days[k] <= te_end]
        if len(train) < 50 or not test:
            continue
        X = np.asarray([[r[f] for f in features] for k in train for r in rows[k]], dtype=float)
        y = np.asarray([r["excess"] for k in train for r in rows[k]], dtype=float)
        usable = [j for j in range(X.shape[1]) if np.isfinite(X[:, j]).any()]
        model = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                              Ridge(alpha=100.0)).fit(X[:, usable], y)
        for k in test:
            Xt = np.asarray([[r[f] for f in features] for r in rows[k]], dtype=float)
            scores[k] = model.predict(Xt[:, usable])
        keys.extend(test)
        print(f"[fold] {fname} train={len(y)} test_days={len(test)}", flush=True)

    variants = {
        "current_group": (lambda day: cur_map, "当前成分快照（含前视）"),
        "pit_group": (pit_map, "按日 PIT 成分"),
        "no_group": (lambda day: {}, "不分组（全市场 Top1）"),
    }
    reports = []
    for name, (fn, desc) in variants.items():
        for skip in (False, True):
            sig = _signals(rows, keys, scores, fn, skip)
            r = _report(name + ("+noRange" if skip else ""), days, mkt, sig, rows)
            r["desc"] = desc
            reports.append(r)
        for fname, tr_end, te_start, te_end in folds:
            kk = [k for k in keys if te_start <= days[k] <= te_end]
            sig = _signals(rows, kk, scores, fn, True)
            r = _report(f"{name}+noRange@{fname}", days, mkt, sig, rows)
            r["desc"] = desc
            reports.append(r)

    print(f"\n{'方案':30s}{'笔数':>6s}{'胜率':>8s}{'均笔净':>9s}{'累计净':>10s}{'回撤':>9s}{'超额':>9s}")
    for r in reports:
        print(f"{r['name']:30s}{r['n']:>6d}{(r['win'] or 0):>7.1f}%{(r['mean'] or 0):>+8.2f}%"
              f"{r['total']:>+9.1f}%{-r['mdd']:>+8.1f}%{(r['excess'] or 0):>+8.2f}%")
    print("\n[前视规模] " + json.dumps(la["snapshots"], ensure_ascii=False))
    out = ROOT / "artifacts" / "pit_lookahead_results.json"
    out.write_text(json.dumps({"level": a.level, "features": features,
                               "lookahead": la, "reports": reports},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果 → {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

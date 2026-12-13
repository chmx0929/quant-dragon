#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""排序第二键是否在系统性挑「贴线突破」的坏票 —— 组内对照。

背景
----
`rank_key("insec")` = `(板块强度, -当日涨幅, 自板块低点涨幅)`。2026-12-08 实测：
元组比较被前两键截断，**第三键只在「同日两只候选都涨停」时才参与**（156 天里 2 天）。
⇒ 现实中的排序其实是**两键**：先选板块，再选**板块内当日涨幅最弱**的那只。

配套的破 MA5 归因（`research/p01/attr_break_ma5.py`）给出的坏票标签是「贴线突破」
（收盘离 MA7 不足 4%，坏组率 50%）。于是有一个必须查的冲突假设：

    「板内当日涨幅最弱」是不是天然就偏向「贴线突破」？

如果成立，说明现行第二键与已知坏票标签同向 ⇒ 不是加第三键能解决的，
而要考虑第二键本身（代价：可能破坏已验证的板块内 alpha）。

口径
----
- 只统计**多候选日**（同一天 ≥2 个候选），单候选日无从比较，排除。
- 「选中者」按内核口径 = rank 元组最大（同分取遍历中第一个）。
- `dist_ma7` 复用 `attr_break_ma5.feats_for`，取**信号日收盘**（无未来函数）。
- 组内排名 1 = 最贴线。
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from research.p01.attr_break_ma5 import build_panel, feats_for, load_cache_path  # noqa: E402
from research.p01.attr_rank_tiebreak import run_probe, trading_calendar  # noqa: E402

BASE_REPORT = ROOT / "reports/v7_base_latest.json"
OUT = ROOT / "artifacts"
TIGHT = 4.0          # 贴线阈值（%），与 attr_break_ma5 的规则 A 一致


def main() -> int:
    probe = run_probe()
    by_day: dict[str, list[dict]] = defaultdict(list)
    for r in probe.rows:
        by_day[r["day"]].append(r)
    (OUT / "rank_probe_rows.json").write_text(
        json.dumps(probe.rows, ensure_ascii=False), encoding="utf-8")
    print(f"[probe] {len(probe.rows)} 条候选 / {len(by_day)} 天（已落盘 rank_probe_rows.json）", flush=True)

    trades = json.loads(BASE_REPORT.read_text(encoding="utf-8"))["trades"]
    cal = trading_calendar()
    idx = {d: i for i, d in enumerate(cal)}

    import pickle
    cache = pickle.loads(load_cache_path().read_bytes())
    all_codes = {r["code"] for r in probe.rows}
    print(f"[面板] 候选股票 {len(all_codes)} 只，装配行情…", flush=True)
    px = build_panel(cache, all_codes)

    # 每笔交易 → 信号日 → 当日候选组
    picks = []
    for t in trades:
        d = str(t["d"])
        if d not in idx or idx[d] == 0:
            continue
        sig = cal[idx[d] - 1]
        grp = by_day.get(sig, [])
        if len(grp) < 2:
            continue
        best = max(grp, key=lambda r: tuple(r["rank"]))
        dists = {}
        for r in grp:
            f = feats_for(px, r["code"], d)
            if f and np.isfinite(f.get("dist_ma7", np.nan)):
                dists[r["code"]] = float(f["dist_ma7"])
        if best["code"] not in dists or len(dists) < 2:
            continue
        order = sorted(dists, key=lambda c: dists[c])          # 贴线 → 远离
        picks.append(dict(
            sig_day=sig, n=len(grp), n_dist=len(dists),
            chosen=best["code"], chosen_dist=round(dists[best["code"]], 2),
            chosen_rank_in_grp=order.index(best["code"]) + 1,
            far_code=order[-1], far_dist=round(dists[order[-1]], 2),
            tight_share=sum(1 for v in dists.values() if v < TIGHT) / len(dists),
            ret=float(t["ret"]), rules=t.get("exit_rules") or [],
        ))

    n = len(picks)
    print(f"\n===== 多候选日且 dist_ma7 可算：{n} 笔 =====", flush=True)
    if not n:
        print("样本不足，无法判断", flush=True)
        return 0

    tight = [p for p in picks if p["chosen_dist"] < TIGHT]
    far = [p for p in picks if p["chosen_dist"] >= TIGHT]
    print(f"  选中者「贴线」(dist_ma7<{TIGHT:g}%) : {len(tight):3d} 笔 "
          f"{100*len(tight)/n:5.1f}%  均值 {np.mean([p['ret'] for p in tight]) if tight else 0:+.2f}%", flush=True)
    print(f"  选中者「非贴线」                 : {len(far):3d} 笔 "
          f"{100*len(far)/n:5.1f}%  均值 {np.mean([p['ret'] for p in far]) if far else 0:+.2f}%", flush=True)

    share = float(np.mean([p["tight_share"] for p in picks]))
    print(f"\n  组内「贴线候选」平均占比         : {100*share:.1f}%", flush=True)
    print(f"  选中者贴线率                     : {100*len(tight)/n:.1f}%", flush=True)
    print(f"  ⇒ 若两者接近，说明第二键**并不特别偏向**贴线票（随机挑选的基线）", flush=True)

    # 若改用「突破幅度最大」作第二键，会换掉多少只
    diff = [p for p in picks if p["far_code"] != p["chosen"]]
    print(f"\n  按「离 MA7 最远」选会换掉         : {len(diff)} 笔 / {n} 笔 "
          f"({100*len(diff)/n:.1f}%)", flush=True)
    if diff:
        a = np.mean([p["ret"] for p in diff])
        b = np.mean([p["ret"] for p in picks if p["far_code"] == p["chosen"]])
        print(f"    被换掉的（现行选中）均值 {a:+.2f}% / 保留的均值 {b:+.2f}%", flush=True)

    # 组内排名分布
    ranks = [p["chosen_rank_in_grp"] for p in picks]
    print(f"\n  选中者在组内 dist 排名（1=最贴线）：中位 {np.median(ranks):.1f}"
          f" / 均值 {np.mean(ranks):.2f} / 组内平均规模 {np.mean([p['n_dist'] for p in picks]):.1f}", flush=True)

    # 坏票率对照
    bad = lambda p: "stock_break_ma5" in p["rules"]        # noqa: E731
    print(f"\n  贴线选中组的破 MA5 率  : {100*sum(map(bad, tight))/max(len(tight),1):.1f}%", flush=True)
    print(f"  非贴线选中组的破 MA5 率: {100*sum(map(bad, far))/max(len(far),1):.1f}%", flush=True)

    (OUT / "rank_choice_stats.json").write_text(
        json.dumps(dict(n=n, tight=len(tight), far=len(far),
                        tight_share_mean=round(share, 4), picks=picks),
                   ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n[产物] artifacts/rank_choice_stats.json", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

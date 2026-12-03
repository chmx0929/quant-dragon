#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""板块强弱与跷跷板：用分钟聚合数据算「开盘→10:00」行业强弱，及其对「10:00→收盘」的预测。"""
from __future__ import annotations
import json, pickle, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "data" / "mins" / "agg5_20240102_20261127.pkl"
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "research/rebuild/mins_sector.json"


def main() -> int:
    agg = pickle.loads(SRC.read_bytes())
    ind = pickle.loads(IND.read_bytes())
    dates = sorted(k for k in agg if k != "_done")
    daily = []
    for d in dates:
        sectors = defaultdict(list)
        for c, v in agg[d].items():
            s = ind.get(c)
            if not s or v["o"] <= 0:
                continue
            sectors[s].append({
                "r10": v["c10"]/v["o"] - 1,
                "r10c": v["c"]/v["c10"] - 1 if v["c10"] > 0 else np.nan,
                "rday": v["c"]/v["o"] - 1,
                "sh": v["v10"]/v["vfull"] if v["vfull"] > 0 else np.nan,
            })
        rows = []
        for s, lst in sectors.items():
            if len(lst) < 3:
                continue
            rows.append({"sector": s, "n": len(lst),
                         "r10": float(np.mean([x["r10"] for x in lst])),
                         "r10c": float(np.nanmean([x["r10c"] for x in lst])),
                         "rday": float(np.mean([x["rday"] for x in lst])),
                         "sh": float(np.nanmean([x["sh"] for x in lst]))})
        if len(rows) >= 8:
            daily.append((d, rows))
    print(f"[days] {len(daily)}")
    # 1) 10:00 强弱的持续性：分位组看 10:00→收盘
    conts = {i: [] for i in range(5)}
    for d, rows in daily:
        rows.sort(key=lambda x: x["r10"])
        n = len(rows)
        for i, r in enumerate(rows):
            q = min(4, i*5//n)
            conts[q].append(r["r10c"])
    print("10:00 强弱 → 10:00-收盘 平均收益（分位，0=最弱）")
    for q in range(5):
        a = np.array(conts[q])
        print(f"  Q{q}: {a.mean()*100:+.3f}%  (n={len(a)})")
    # 2) 跷跷板：当日最强板块 vs 最弱板块的 10:00 涨幅差、以及两者后续
    spread, top_next, bot_next = [], [], []
    for d, rows in daily:
        rows.sort(key=lambda x: x["r10"])
        spread.append(rows[-1]["r10"] - rows[0]["r10"])
        top_next.append(rows[-1]["r10c"]); bot_next.append(rows[0]["r10c"])
    spread = np.array(spread); top_next = np.array(top_next); bot_next = np.array(bot_next)
    print(f"最强-最弱板块 10:00 涨幅差: mean {spread.mean()*100:.2f}pp p90 {np.percentile(spread,90)*100:.2f}pp")
    print(f"最强板块 10:00→收盘 {top_next.mean()*100:+.3f}% | 最弱板块 {bot_next.mean()*100:+.3f}%")
    # 3) 放量集中度：早盘量占比最高的板块，后续表现
    hi_sh, lo_sh = [], []
    for d, rows in daily:
        rows.sort(key=lambda x: x["sh"])
        hi_sh.append(rows[-1]["r10c"]); lo_sh.append(rows[0]["r10c"])
    print(f"早盘量占比最高板块 10:00→收盘 {np.mean(hi_sh)*100:+.3f}% | 最低 {np.mean(lo_sh)*100:+.3f}%")
    res = {"days": len(daily),
           "continuation": {f"Q{q}": round(float(np.mean(conts[q]))*100, 3) for q in range(5)},
           "spread_mean_pp": round(float(spread.mean())*100, 2),
           "top_next": round(float(top_next.mean())*100, 3),
           "bot_next": round(float(bot_next.mean())*100, 3),
           "hi_vol_next": round(float(np.mean(hi_sh))*100, 3),
           "lo_vol_next": round(float(np.mean(lo_sh))*100, 3)}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

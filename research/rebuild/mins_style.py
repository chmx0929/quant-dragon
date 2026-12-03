#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跷跷板：红利/价值（老登）vs 科技成长 —— 存量资金下的板块轮动。

数据：5 分钟聚合（agg5），行业来自 industry_map。
输出：research/rebuild/mins_style.json
"""
from __future__ import annotations
import json, pickle, sys
from collections import defaultdict
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "data" / "mins" / "agg5_20240102_20261127.pkl"
IND = ROOT / "research/selection_lab/industry_map.pkl"
OUT = ROOT / "research/rebuild/mins_style.json"

DIV = {"银行", "保险", "煤炭开采", "火力发电", "水力发电", "新型电力", "石油开采",
       "石油加工", "全国地产", "区域地产", "房产服务", "建筑工程", "水运", "白酒"}
TECH = {"半导体", "元器件", "通信设备", "软件服务", "互联网", "IT设备", "电气设备",
        "电信运营", "影视音像", "专用机械"}


def main() -> int:
    agg = pickle.loads(SRC.read_bytes())
    ind = pickle.loads(IND.read_bytes())
    dates = sorted(k for k in agg if k != "_done")
    rows = []
    for d in dates:
        buckets = {"div": [], "tech": []}
        for c, v in agg[d].items():
            s = ind.get(c)
            if not s or v["o"] <= 0:
                continue
            if s in DIV:
                buckets["div"].append(v)
            elif s in TECH:
                buckets["tech"].append(v)
        if len(buckets["div"]) < 5 or len(buckets["tech"]) < 20:
            continue
        rec = {"date": d}
        for k, lst in buckets.items():
            rec[k + "_open10"] = float(np.mean([x["c10"]/x["o"] - 1 for x in lst]))
            rec[k + "_10close"] = float(np.mean([x["c"]/x["c10"] - 1 for x in lst]))
            rec[k + "_day"] = float(np.mean([x["c"]/x["o"] - 1 for x in lst]))
            rec[k + "_sh"] = float(np.mean([x["v10"]/x["vfull"] for x in lst if x["vfull"] > 0]))
        rows.append(rec)
    print(f"[days] {len(rows)}")
    d10 = np.array([r["div_open10"] for r in rows]); t10 = np.array([r["tech_open10"] for r in rows])
    d10c = np.array([r["div_10close"] for r in rows]); t10c = np.array([r["tech_10close"] for r in rows])
    dday = np.array([r["div_day"] for r in rows]); tday = np.array([r["tech_day"] for r in rows])

    def corr(a, b):
        return float(np.corrcoef(a, b)[0, 1])

    print(f"全天收益相关性（红利 vs 科技）：{corr(dday, tday):+.3f}")
    print(f"10:00 前收益相关性：{corr(d10, t10):+.3f}")
    print(f"10:00→收盘 相关性：{corr(d10c, t10c):+.3f}")
    # 跷跷板：早盘红利强势（相对科技）时，科技尾盘如何
    spread = d10 - t10
    q = np.quantile(spread, [0.2, 0.4, 0.6, 0.8])
    groups = defaultdict(lambda: {"tech": [], "div": []})
    for s, dn, tn in zip(spread, d10c, t10c):
        idx = 0 if s <= q[0] else 1 if s <= q[1] else 2 if s <= q[2] else 3 if s <= q[3] else 4
        groups[idx]["tech"].append(tn); groups[idx]["div"].append(dn)
    print("早盘风格差（红利−科技）分位 → 10:00~收盘收益")
    out_g = {}
    for k in range(5):
        t = np.array(groups[k]["tech"]); d = np.array(groups[k]["div"])
        out_g[k] = {"n": len(t), "tech": round(float(t.mean())*100, 3), "div": round(float(d.mean())*100, 3)}
        print(f"  Q{k}: n={len(t)} 科技 {t.mean()*100:+.3f}% | 红利 {d.mean()*100:+.3f}%")
    res = {"days": len(rows),
           "corr_day": round(corr(dday, tday), 3),
           "corr_open10": round(corr(d10, t10), 3),
           "corr_10close": round(corr(d10c, t10c), 3),
           "groups": out_g}
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

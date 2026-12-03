#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开盘30分钟量能能否预估全天量？+ 板块强弱（先用试点数据）。"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "data" / "mins" / "agg5_20240102_20261127.pkl"
OUT = ROOT / "research/rebuild/mins_ramp.json"


def main() -> int:
    agg = pickle.loads(SRC.read_bytes())
    dates = sorted(k for k in agg if k != "_done")
    rows = []
    for d in dates:
        for c, v in agg[d].items():
            if v["vfull"] <= 0:
                continue
            rows.append((d, c, v["v10"]/v["vfull"], v["v1030"]/v["vfull"], v["vfull"], v["v10"],
                         v["c10"]/v["o"] - 1, v["c"]/v["o"] - 1))
    print(f"[rows] {len(rows)}")
    share10 = np.array([r[2] for r in rows])
    share1030 = np.array([r[3] for r in rows])
    print(f"10:00 成交量占全天: mean {share10.mean()*100:.1f}% median {np.median(share10)*100:.1f}% "
          f"p10 {np.percentile(share10,10)*100:.1f}% p90 {np.percentile(share10,90)*100:.1f}%")
    print(f"10:30 占比: mean {share1030.mean()*100:.1f}% median {np.median(share1030)*100:.1f}%")
    # 用「每只股票历史中位占比」预估全天量
    by_stock = {}
    for r in rows:
        by_stock.setdefault(r[1], []).append(r)
    errs = []
    for c, rs in by_stock.items():
        if len(rs) < 60:
            continue
        sh = np.array([x[2] for x in rs])
        med = float(np.median(sh))
        v10 = np.array([x[5] for x in rs]); vfull = np.array([x[4] for x in rs])
        est = v10 / med
        mape = float(np.mean(np.abs(est - vfull) / vfull))
        errs.append(mape)
    print(f"用历史中位占比预估全天量：MAPE {np.mean(errs)*100:.1f}%（{len(errs)} 只股票）")
    # 量能占比与当日涨跌的关系（早盘放量是否预示全天更强）
    hi = share10 > np.median(share10)
    ret_hi = np.array([r[7] for r in rows if r[2] > np.median(share10)])
    ret_lo = np.array([r[7] for r in rows if r[2] <= np.median(share10)])
    print(f"早盘放量组 全天涨跌均值 {ret_hi.mean()*100:+.2f}% | 缩量组 {ret_lo.mean()*100:+.2f}%")
    OUT.write_text(json.dumps({"rows": len(rows), "share10_mean": round(float(share10.mean()), 4),
                               "share10_median": round(float(np.median(share10)), 4),
                               "share1030_mean": round(float(share1030.mean()), 4),
                               "stock_mape_mean": round(float(np.mean(errs)), 4),
                               "n_stocks": len(errs)}, ensure_ascii=False, indent=1), encoding="utf-8")
    print("OK", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

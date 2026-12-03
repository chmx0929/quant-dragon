#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对回测结果施加"竞价确认"过滤，比较扣掉强竞价笔数后的累计收益。

用法：python scripts/auction_filter_test.py <backtest.json> [阈值...]
"""
from __future__ import annotations
import json, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")


def cum(rets):
    return (np.prod([1 + x for x in rets]) - 1) * 100


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: auction_filter_test.py <backtest.json> [阈值...]")
        return 2
    p = Path(sys.argv[1])
    argv = sys.argv[2:]
    maxpos = 1.0
    if argv and argv[0].startswith("maxpos="):
        maxpos = float(argv[0].split("=")[1]); argv = argv[1:]
    ths = [float(x) for x in argv] or [0.3, 0.5, 0.8]
    d = json.loads(p.read_text(encoding="utf-8").replace("NaN", "null"))
    tr = d.get("trades") or []
    au = pickle.loads((ROOT / "data/auction/auction_o.pkl").read_bytes())
    mkt = pickle.loads(sorted((ROOT / "data/backtest/cache").glob("marketx_20220104_*.pkl"))[-1].read_bytes())
    days = sorted(str(k) for k in mkt)
    idx = {x: i for i, x in enumerate(days)}
    rows = []
    for t in tr:
        i = idx.get(str(t["d"]))
        if i is None or i + 1 >= len(days):
            continue
        bd = days[i + 1]
        a = (au.get(bd) or {}).get(t["c"])
        if not a or a["o"] <= 0:
            continue
        rows.append(((a["c"] / a["o"] - 1) * 100, t["ret"] / 100))
    # ★ 按仓位权重复利：回测里每笔实际只贡献 1/max_pos（1仓=1.0，3仓=1/3）
    maxpos = maxpos or 1.0
    if maxpos <= 0:
        maxpos = 1.0
    rows = [(r[0], r[1] / maxpos) for r in rows]
    base = cum([r[1] for r in rows])
    print(f"{p.name}: 可用 {len(rows)} 笔 | 基准累计 {base:.1f}%")
    for th in ths:
        keep = [r[1] for r in rows if r[0] <= th]
        print(f"  剔除竞价涨>{th:>4}%: 保留 {len(keep):>4} 笔 → 累计 {cum(keep):8.1f}%  (差 {cum(keep)-base:+.1f}pp)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

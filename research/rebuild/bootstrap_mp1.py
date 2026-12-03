#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""蒙特卡洛/自助法：对当前配置的交易做 bootstrap，估计收益与回撤的置信区间。

⚠ 口径：仓库里现有 bootstrap 结果是**旧基准（111 笔 / +610.9%）**下跑的，
  当前基准为 108 笔 / +770.52%（排北交所 920 + PIT-ST 后；旧基准 110 笔 / +807.4%）。重跑本脚本会得到新的区间，
  但「p95 回撤 62.7% 远高于逐笔口径的 50.0%」这个结论方向不会变（逐笔回撤天然低估）。"""
from __future__ import annotations
import json, sys
from pathlib import Path
import numpy as np

ROOT = Path(r"E:/quant-dragon")
sys.path.insert(0, str(ROOT))
SRC = ROOT / "research" / "rebuild" / "mp1.json"
OUT = ROOT / "research" / "rebuild" / "bootstrap_mp1.json"


def mdd_of(rets: np.ndarray) -> float:
    eq = np.cumprod(1 + rets)
    peak = np.maximum.accumulate(eq)
    return float(((peak - eq) / peak).max())


def main() -> int:
    d = json.loads(SRC.read_text(encoding="utf-8").replace("NaN", "null"))
    trades = d.get("trades") or []
    rets = np.array([t["ret"] / 100 for t in trades])
    n = len(rets)
    print(f"样本 {n} 笔，实际累计 {(np.prod(1+rets)-1)*100:.1f}%，回撤 {mdd_of(rets)*100:.1f}%")
    rng = np.random.default_rng(20261201)
    B = 5000
    cums, mdds = [], []
    for _ in range(B):
        s = rng.choice(rets, size=n, replace=True)
        cums.append(float(np.prod(1 + s) - 1))
        mdds.append(mdd_of(s))
    cums = np.array(cums); mdds = np.array(mdds)
    q = lambda a, p: float(np.percentile(a, p))
    res = {
        "n_trades": n,
        "actual_cum_pct": round(float((np.prod(1+rets)-1)*100), 2),
        "actual_mdd_pct": round(mdd_of(rets)*100, 2),
        "boot_cum_p05": round(q(cums, 5)*100, 1),
        "boot_cum_p25": round(q(cums, 25)*100, 1),
        "boot_cum_median": round(q(cums, 50)*100, 1),
        "boot_cum_p75": round(q(cums, 75)*100, 1),
        "boot_cum_p95": round(q(cums, 95)*100, 1),
        "boot_prob_positive": round(float((cums > 0).mean())*100, 1),
        "boot_mdd_p50": round(q(mdds, 50)*100, 1),
        "boot_mdd_p95": round(q(mdds, 95)*100, 1),
        "boot_trades_per_year": round(n/5, 1),
    }
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

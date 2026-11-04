# -*- coding: utf-8 -*-
"""把「每日 1 个信号 + 持有 H 天」按**真实组合**口径重算（资金分 H 份）。

为什么必须重算
  `alpha_rank.py` 的累计净值是"每笔都用全部资金复利"，这对 H=1 成立，
  但对 H>1 是**错的**：每天开 1 仓、持有 20 天 ⇒ 稳态同时持有 20 仓，
  每仓最多占资金 1/20。原算法因此把收益放大了约 H 倍（H=20 时算出 +22,000,000%）。

本脚本口径
  · 资金等分为 H 份，每份在信号日 T+1 开盘买入、T+1+H 开盘卖出
  · 组合日收益 = Σ(每仓权重 × 当日价格变动)，权重 1/H
  · 计入双边成本 0.20%（在开仓日一次性扣）
  · 输出：年化、波动、最大回撤、夏普（无风险利率取 0）、2026 分段

用法
  python scripts/portfolio_h.py --file data/optimize/alpha_rank.jsonl --h 20
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MKT = ROOT / "data" / "backtest" / "cache" / "marketx_20240102_20261027.pkl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(ROOT / "data" / "optimize" / "alpha_rank.jsonl"))
    ap.add_argument("--h", type=int, default=20)
    ap.add_argument("--cost", type=float, default=0.0020)
    ap.add_argument("--from", dest="dfrom", default=None, help="统计起点（YYYYMMDD）")
    ap.add_argument("--to", dest="dto", default=None, help="统计终点（YYYYMMDD）")
    a = ap.parse_args()

    recs = [json.loads(l) for l in Path(a.file).read_text(encoding="utf-8").splitlines() if l.strip()]
    mkt = pickle.load(open(MKT, "rb"))
    days = sorted(mkt)
    di = {d: i for i, d in enumerate(days)}
    H = a.h

    # 每笔：入场日 idx、出场日 idx、逐日收益序列
    pos = []
    for r in recs:
        k = di.get(r["date"])
        if k is None:
            continue
        e, x = k + 1, k + 1 + H
        if x >= len(days):
            continue
        seq = []
        ok = True
        for j in range(e, x):
            b0 = (mkt.get(days[j]) or {}).get(r["code"])
            b1 = (mkt.get(days[j + 1]) or {}).get(r["code"])
            if not b0 or not b1 or not b0.get("close") or not b1.get("close"):
                ok = False
                break
            seq.append(float(b1["close"]) / float(b0["close"]) - 1)
        if not ok or len(seq) != H:
            continue
        pos.append((e, x, seq))

    if not pos:
        print("无可用持仓")
        return 2

    # 逐日组合收益
    d0, d1 = min(p[0] for p in pos), max(p[1] for p in pos)
    w = 1.0 / H
    daily = []
    for j in range(d0, d1):
        tot = 0.0
        n_active = 0
        for (e, x, seq) in pos:
            if e <= j < x:
                tot += w * seq[j - e]
                n_active += 1
        daily.append((days[j], tot, n_active))

    if a.dfrom:
        daily = [d for d in daily if d[0] >= a.dfrom]
    if a.dto:
        daily = [d for d in daily if d[0] <= a.dto]
    arr = np.array([d[1] for d in daily])
    # 成本：每个开仓日扣 1/H × cost
    cost_days: dict[str, int] = {}
    for (e, _x, _s) in pos:
        cost_days[days[e]] = cost_days.get(days[e], 0) + 1
    arr2 = np.array([d[1] - cost_days.get(d[0], 0) * w * a.cost for d in daily])

    def stats(x, tag):
        eq = np.cumprod(1 + x)
        ann = (eq[-1] ** (244 / len(x)) - 1) * 100
        vol = x.std() * np.sqrt(244) * 100
        mdd = float(np.min(eq / np.maximum.accumulate(eq) - 1)) * 100
        sharpe = (x.mean() * 244) / (x.std() * np.sqrt(244)) if x.std() > 0 else 0
        print(f"  {tag}: {len(x):4d}天 日均 {x.mean()*100:+.4f}% 年化 {ann:+7.1f}% "
              f"波动 {vol:5.1f}% 最大回撤 {mdd:6.1f}% 夏普 {sharpe:5.2f} 累计 {(eq[-1]-1)*100:+9.1f}%")

    print(f"持有 {H} 日 · 资金分 {H} 份 · 双边成本 {a.cost*100:.2f}%")
    print(f"持仓区间 {d0}~{d1}，平均同时持仓 {np.mean([d[2] for d in daily]):.1f} 只")
    stats(arr, "毛收益  ")
    stats(arr2, "扣成本后")
    m26 = np.array([x for d, x in zip([t[0] for t in daily], arr2) if d >= "20260101"])
    if len(m26):
        stats(m26, "扣成本·2026")
    m25 = np.array([x for d, x in zip([t[0] for t in daily], arr2) if d < "20260101"])
    if len(m25):
        stats(m25, "扣成本·2025")
    return 0


if __name__ == "__main__":
    sys.exit(main())

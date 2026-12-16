#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建 2022–2026 全股票池（而非仅 323 概念池）的历史 as-of 特征，用于同群分类回测。

只写研究目录：data/live/a21337/group_backtest/full_features.parquet
不修改现有 full_tape/witness/anchor 产物，不修改 live。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from research.p01.business_grid.discovery import (  # noqa: E402
    factors as ft,
    links,
    panel,
    reviewed,
    risk_candidates as rc,
    strict,
)

OUT = ROOT / "data/live/a21337/group_backtest"
FIELDS = (
    "proof", "wave", "witness1", "witness2", "own60", "own20", "supports",
    "sources", "ranked", "viafit", "available", "base", "rise", "intra",
    "regular1", "regular2", "regular3", "order",
)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    parts = []
    with reviewed.use(), strict.use():
        with rc.base(False) as (b, _rows, _old):
            a = b.a
            blocks = list(links.blocks(a.p))
            for bi, (index, _stop) in enumerate(blocks):
                raw = panel.block(a, index)
                frame = panel.aligned(a, raw, "stock", None)
                proof = raw.loc[frame.index]
                for name in FIELDS:
                    if name in proof.columns and name not in frame.columns:
                        frame[name] = proof[name]
                for name in ("proof", "wave", "witness1", "witness2", "own60", "own20", "supports", "sources", "ranked", "viafit"):
                    if name in proof.columns:
                        frame[name] = proof[name]
                frame["agreed"] = proof["agree"].to_numpy() if "agree" in proof.columns else 0
                frame["endorsed"] = (((frame["proof"] >= 0) & ((frame["proof"] % 4) >= 2))).astype("int8")
                frame["intra"] = frame.t.to_numpy(int) - int(a.begin)
                # 价格窗口：branch1 反弹深度（prev8..11）；branch2 放量启动位图（w=5..20）。
                t = frame.t.to_numpy(int); j = frame.j.to_numpy(int)
                px = a.p.adj; amt = a.p.amount
                launch = np.zeros(len(frame), dtype=np.int32)
                with np.errstate(invalid="ignore", divide="ignore"):
                    for w in range(5, 21):
                        avg = ft.roll(px, w)
                        now = ft.ratio(px[t, j], avg[t, j]).astype(np.float32)
                        old = ft.ratio(px[t - 1, j], avg[t - 1, j]).astype(np.float32)
                        vol = (amt[t, j] / ft.roll(amt, w)[t, j]).astype(np.float32)
                        now[np.abs(now) < 1e-10] = 0
                        up = (now > 0) & (old < 4) & (vol > 1.75)
                        launch |= np.where(up, np.int32(1 << (w - 5)), np.int32(0))
                        if w in (8, 9, 10, 11):
                            frame["prev" + str(w)] = ft.ratio(px[t - 1, j], px[t - w, j]).astype(np.float32)
                frame["launch"] = launch
                parts.append(frame)
                print("block", bi, len(frame), "total", sum(len(p) for p in parts), "elapsed", round(time.time() - t0, 1), flush=True)
    x = pd.concat(parts, ignore_index=True)
    # 保留回测需要的轻量列，避免 1GB+ 中间表；分组/趋势字段稍后由 as-of 组计算。
    keep = [
        "t", "j", "theme", "wave", "proof", "sources", "supports", "ranked", "verified", "ratio",
        "agreed", "endorsed", "available", "base", "rise", "intra", "regular1", "regular2", "regular3",
        "price", "amount", "mv", "r1", "r3", "r5", "r10", "r20", "r60",
        "ma5", "ma7", "ma10", "ma20", "ma60", "body", "location", "upper", "lower", "low20", "high20",
        "std20", "vol5", "vol10", "vol20", "rise", "prev8", "prev9", "prev10", "prev11", "launch",
    ]
    keep = [c for c in dict.fromkeys(keep) if c in x.columns]
    x = x[keep].copy()
    x.to_parquet(OUT / "full_features.parquet", index=False, compression="zstd")
    print("saved", x.shape, "cols", len(x.columns), "elapsed", round(time.time() - t0, 1), flush=True)


if __name__ == "__main__":
    main()

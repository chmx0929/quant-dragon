# -*- coding: utf-8 -*-
"""市场题材：从全市场同花顺概念/行业里按热度挑题材（2026-11-16）。

背景：线上题材池只有 ~12 个（舆情 + 涨停梯队），而全市场有 700+ 概念。
用户要求「把市场题材接入」——本模块提供纯函数：读 `quantbox_concepts.json`
（Tushare ths_index/ths_daily 快照，含每个概念的当日涨跌幅与成分数），
按涨幅/成分数筛出 Top-K，供 engine.pick 并入题材池。

边界：概念涨跌幅是**该快照日**的口径（盘前=上一交易日，盘中=最近一次刷新），
不是实时概念涨幅；成分数来自 ths_index 的 count 字段。
"""
from __future__ import annotations

import json
from pathlib import Path


def top_market_themes(path, k, exclude=(), min_pct=0.5, min_members=5):
    """返回按当日涨幅排序的 Top-K 概念（排除 exclude 里的题材名）。"""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = []
    for r in d.get("rows") or []:
        name = str(r.get("name") or "").strip()
        code = str(r.get("code") or "").strip()
        pct = r.get("changePct")
        n = r.get("n")
        if not name or not code or pct is None:
            continue
        try:
            pct = float(pct)
            n = int(n or 0)
        except (TypeError, ValueError):
            continue
        if pct < min_pct or n < min_members or name in exclude:
            continue
        rows.append({"theme": name, "ths_code": code, "pct": round(pct, 2), "members": n})
    rows.sort(key=lambda x: (-x["pct"], -x["members"], x["theme"]))
    return rows[:k]
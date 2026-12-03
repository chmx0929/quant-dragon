# -*- coding: utf-8 -*-
"""横截面上下文因子：市场宽度、行业中性、行业动量。

与个股量价因子分开的原因：这些量**不属于任何一只股票**，而是当日全市场/行业
的聚合量。混在个股循环里计算，既无法复用，也无法在 IC 分析时单独检查
「是不是全市场同涨同跌造成的伪信号」。

口径
----
- 只用**当日及以前**的横截面，不含未来数据；
- 行业归属取 `pit_stock_meta.industry`，缺失归入 `"未知"`（与原实现一致）；
- 只统计有收盘价的标的，停牌/无行情的不计入分母。
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Mapping


def _pct(row) -> float:
    try:
        v = float((row or {}).get("pct_chg"))
        return v if v == v else 0.0
    except (TypeError, ValueError):
        return 0.0


def breadth(quotes: Mapping[str, dict]) -> tuple[float, int]:
    """全市场上涨家数占比；返回 `(breadth, 有效家数)`，无有效标的时 breadth=NaN。"""
    ups = total = 0
    for row in quotes.values():
        if not row or not row.get("close"):
            continue
        total += 1
        ups += int(_pct(row) > 0)
    return (ups / total if total else float("nan"), total)


def limit_ratio(limits, total: int) -> float:
    """涨停家数 / 全市场家数；分母至少为 1（与原实现一致）。"""
    return len(limits or ()) / max(total, 1)


def industry_median(quotes: Mapping[str, dict],
                    industry: Mapping[str, str | None]) -> dict[str, float]:
    """各行业当日涨跌幅中位数；行业缺失归入 `"未知"`。"""
    by_ind: dict[str, list[float]] = defaultdict(list)
    for code, row in quotes.items():
        if not row or not row.get("close"):
            continue
        by_ind[industry.get(code) or "未知"].append(_pct(row))
    return {k: statistics.median(v) for k, v in by_ind.items() if v}


def industry_momentum(quotes: Mapping[str, dict], prev_quotes: Mapping[str, dict],
                      industry: Mapping[str, str | None]) -> dict[str, float]:
    """各行业 5 日动量（中位数，**小数未乘 100**，与原实现一致）；要求两日均有权重价格。"""
    by_ind: dict[str, list[float]] = defaultdict(list)
    for code, row in quotes.items():
        base = (prev_quotes or {}).get(code)
        if not base or not row.get("close") or not base.get("close"):
            continue
        by_ind[industry.get(code) or "未知"].append(
            float(row["close"]) / float(base["close"]) - 1)
    return {k: statistics.median(v) for k, v in by_ind.items() if v}

# -*- coding: utf-8 -*-
"""公司行动桥接的「开盘→开盘」总收益标签（单一口径源）。

Tushare `daily` 的 open/close 是**未复权**价，但 `pre_close` 在除权除息日已按
公司行动调整。直接用 `open[T+3] / open[T+1] - 1` 会把除权缺口算成暴跌，
也会让训练标签与 `short_horizon.simulate`（用 pre_close 桥接持仓）不一致。

设 f_j = close_j / pre_close_j（第 j 日总收益因子），则：

    TR_open(k+1) = TR_close(k) * open(k+1) / pre_close(k+1)
    TR_open(k+h) = TR_close(k) * prod(f_{k+1..k+h-1}) * open(k+h) / pre_close(k+h)

    ret = TR_open(k+h) / TR_open(k+1) - 1

无公司行动时自动退化为 open(k+h)/open(k+1)-1。
"""
from __future__ import annotations


def open_to_open_tr(market: dict, days: list[str], code: str, k: int,
                    hold: int = 3) -> float | None:
    """返回 T+1 开盘 → T+hold 开盘的复权收益；行情缺失或价格非法返回 None。"""
    if hold < 1 or k + hold >= len(days):
        return None
    b1 = (market.get(days[k + 1]) or {}).get(code)
    bh = (market.get(days[k + hold]) or {}).get(code)
    if not b1 or not bh:
        return None
    try:
        pc1, op1 = float(b1["pre_close"]), float(b1["open"])
        pch, oph = float(bh["pre_close"]), float(bh["open"])
        if min(pc1, op1, pch, oph) <= 0:
            return None
        num = oph / pch
        den = op1 / pc1
        for j in range(k + 1, k + hold):
            bj = (market.get(days[j]) or {}).get(code)
            if not bj:
                return None
            cl, pc = float(bj["close"]), float(bj["pre_close"])
            if min(cl, pc) <= 0:
                return None
            num *= cl / pc
        return num / den - 1
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return None

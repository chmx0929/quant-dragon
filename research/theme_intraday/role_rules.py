"""日线和周更展示共用的段内归因。按成员分位独立判断，显式保留并列和重叠。"""

from __future__ import annotations

import math

LABELS = ("龙头", "中军", "弹性", "小弟")
RULESET = "rotation-v3"


def assign(records, move):
    """输入增长率用小数。每股一条统计，返回每股角色位掩码，0 表示没有角色。

    first 为收盘涨幅首次达到 max(3%, 行情涨幅的一半) 的日期。起点日不计。
    surge 为波段最大单日收盘涨幅，avg_amt 为起点前 20 日有报价日的日均成交额。
    """
    n = len(records)
    if n < 3 or not math.isfinite(move) or move <= 0:
        return [0] * n
    if len({r["code"] for r in records}) != n:
        raise ValueError("同一轮不可重复统计同一证券")

    def threshold(field, prop):
        values = sorted((r[field] for r in records), reverse=True)
        return values[math.ceil(n * prop) - 1]

    leader = threshold("gain", 0.10)
    anchor = threshold("avg_amt", 0.15)
    flex = threshold("surge", 0.20)
    earliest = min(
        (r["first"] for r in records if r["first"] is not None), default=None
    )
    result = []
    for r in records:
        mask = 0
        peak, end = r["gain"], r["end_gain"]
        if peak >= max(leader, move) and end >= 0.50 * move:
            mask |= 1
        if (
            r["avg_amt"] > 0
            and r["avg_amt"] >= anchor
            and peak >= 0.65 * move
            and end >= 0.35 * move
        ):
            mask |= 2
        if (
            r["surge"] > 0
            and r["surge"] >= flex
            and peak >= 0.90 * move
            and end >= 0.35 * move
        ):
            mask |= 4
        if (
            r["first"] is not None
            and r["first"] > earliest
            and peak >= 0.75 * move
            and end >= 0.45 * move
        ):
            mask |= 8
        result.append(mask)
    return result


def names(mask):
    return [role for k, role in enumerate(LABELS) if int(mask) & (1 << k)]

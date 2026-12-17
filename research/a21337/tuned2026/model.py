"""旧版双分支选股。仅用于历史归因与对照。"""

import numpy as np
from online.a21337.model import Panel as Panel, build as build
from online.a21337.provider import check
from . import spec as cfg


def branch(market):
    """只选一侧。所选一侧的市场门不通过时禁止跨侧递补。"""
    check(
        0 <= market["above20"] <= 1
        and 0 <= market["advance"] <= 1
        and np.isfinite(market["market_vol"])
        and market["market_vol"] > 0
        and 0 <= market["sentiment"] <= 100
        and market["limit_up"] >= 0,
        "市场指标无效",
    )
    if market["above20"] >= cfg.BREADTH_SPLIT:
        return cfg.LEADER, bool(
            market["sentiment"] >= cfg.SENTIMENT_MIN and market["limit_up"] >= cfg.LIMIT_UP_MIN
        )
    return cfg.BREAKOUT, bool(
        market["market_vol"] > cfg.AMOUNT_RATIO and market["advance"] > cfg.ADVANCE_MIN
    )


def rank(features, eligible, leg):
    """在全池同一风险掩码内打分。最高分相同取代码顺序最前者。"""
    v = features.astype(np.float64, copy=False)
    r, r5, body, loc, vol, ma, prev = v[:, [0, 2, 5, 6, 9, 12, 19]].T
    strength, g1, g3, g5, g20, breadth = v[:, [25, 28, 29, 30, 32, 33]].T
    base = (
        eligible
        & (v[:, 7] >= leg.min_amount)
        & (v[:, 8] > 2)
        & (-9.8 < r)
        & (r < 9.8)
        & np.isfinite(v[:, [2, 4, 5, 9]]).all(axis=1)
    )
    grouped = (g1 > 0) & (breadth >= 0.5)
    shape = (r > leg.min_gain) & (loc > leg.min_location) & (prev < leg.max_prev)
    if leg == cfg.LEADER:
        grouped &= (strength >= 0.5) & (g3 > 0)
        shape &= (body > 1) & (ma > 0)
        score = 2 * loc + np.minimum(4, vol) + 0.35 * body + 2 * strength + breadth + 0.2 * g1
    else:
        check(leg == cfg.BREAKOUT, "未知买入规则")
        base &= v[:, 8] >= 3
        shape &= (vol > 1.1) & (v[:, 15] > 0) & (ma > 1)
        score = -r5 + 0.75 * r + loc + np.nan_to_num(g5) + 0.2 * np.nan_to_num(g20)
    pool = base & grouped & shape & np.isfinite(score)
    best = int(np.argmax(np.where(pool, score, -np.inf))) if pool.any() else -1
    return (
        best,
        float(score[best]) if best >= 0 else None,
        {
            "liquid": int(base.sum()),
            "group": int((base & grouped).sum()),
            "technical": int(pool.sum()),
        },
    )


def decide(panel, blocked, position):
    """返回可发布信号和逐级漏斗。风险在排名前剔除，持仓时不产生新买单。"""
    leg, gate = branch(panel.market)
    allowed = panel.valid & ~np.isin(panel.codes, list(blocked))
    idx, score, counts = rank(panel.features, allowed, leg)
    buy = bool(gate and position is None and idx >= 0)
    reason = (
        "已有持仓"
        if position
        else "市场门未通过"
        if not gate
        else "无合格股票"
        if idx < 0
        else "待次晨复核"
    )
    funnel = dict(
        base=int(panel.valid.sum()),
        allowed=int(allowed.sum()),
        **counts,
        market=counts["technical"] if gate else 0,
        final=int(buy),
    )
    result = dict(
        **panel.market,
        market_gate=gate,
        side=leg.buy,
        branch=leg.name,
        hold_days=leg.hold,
        entry_cap_pct=leg.cap,
        exit_rule=leg.sell,
        has_buy=buy,
        has_sell=bool(position and position["exit_reason"]),
        code=str(panel.codes[idx]) if buy else "",
        name=str(panel.names[idx]) if buy else "",
        rank_score=score if buy else None,
        reason=reason,
        funnel_counts=funnel,
    )
    if buy:
        result["factors"] = {
            key: float(panel.features[idx, col]) if np.isfinite(panel.features[idx, col]) else None
            for col, key in enumerate(
                "r1 r3 r5 r10 r20 body loc amount price vol5 _ _ ma5 _ ma20 high10 _ _ _ prev5 _ _ _ _ n strength _ core g1 g3 g5 g10 g20 breadth".split()
            )
            if key != "_"
        }
    return result

"""GH45 当晚的首名、资金分配和报价。分支按信号日锁定，后续行情只影响退出。"""

from __future__ import annotations

import math
from dataclasses import asdict

import numpy as np

from config import a21337_gh45 as cfg
from .. import model, sizing
from ..provider import check
from . import market

LABELS = dict(
    base="基础池",
    allowed="风险后",
    liquid="基础量价后",
    group="同群后",
    technical="条件后",
    market="市场门并集",
    ranking="排序层",
    momentum="首名动量",
    mature="成熟情绪门",
    defense="K风险门",
    final="最终买单",
)


def gates(m, regime):
    leg, original = model.branch(m)
    mature = (
        (
            regime["mature"] >= cfg.base.SENTIMENT_MIN
            and m["limit_up"] >= cfg.base.LIMIT_UP_MIN
        )
        if leg.buy == cfg.LEADER
        else original
    )
    return leg, bool(original), bool(mature)


def select(panel, regime, blocked, conflicts, raw, groups):
    """入围首名不受已有持仓、K 拦截或后续晨核影响。领涨动量不足不递补。"""
    leg, old, mature = gates(panel.market, regime)
    gate = old or mature
    allowed = panel.valid & ~np.isin(panel.codes, list(blocked))
    i, score, _, masks = model._rank_parts(panel.features, allowed, leg, select=gate)
    eligible = i >= 0
    ma = (
        float(panel.features[i, 12])
        if eligible and np.isfinite(panel.features[i, 12])
        else None
    )
    passed = (
        sizing.momentum_pass(leg.buy, ma)
        if eligible and leg.buy == cfg.LEADER
        else None
    )
    exists = eligible and passed is not False
    symbol = str(panel.codes[i]) if eligible else ""
    name = str(panel.names[i]) if eligible else ""
    signal = None
    if exists:
        atr5, a0 = market.volatility(raw, symbol)
        signal = dict(
            day=panel.day,
            code=symbol,
            name=name,
            side=leg.buy,
            branch=leg.name,
            amount=float(panel.features[i, 7]),
            atr5=atr5,
            a0=a0,
            group=groups.get(symbol, {}),
        )
    before = {"base": panel.valid, "allowed": allowed, **masks}
    counts = {k: int(v.sum()) for k, v in before.items()}
    stocks = [
        f"{panel.codes[j]} {panel.names[j]}"
        for j in np.flatnonzero(
            next(
                (mask for mask in reversed(before.values()) if mask.any()),
                np.zeros_like(allowed),
            )
        )
    ]
    counts.update(
        market=counts["technical"] if gate else 0,
        ranking=int(eligible),
        momentum=int(exists),
        mature=int(exists and mature),
        defense=int(exists and mature and not regime["skip"]),
    )
    reason = (
        "市场门未通过"
        if not gate
        else "无合格股票"
        if not eligible
        else "领涨首名动量不足或缺失，不递补"
        if not exists
        else "仅通过原情绪门，记录机会，不开仓"
        if not mature
        else "K 风险拦截新增"
        if regime["skip"]
        else "主板行情与价格边界冲突，暂停新增"
        if conflicts
        else "策略暂停新增"
        if cfg.STATUS != "active"
        else ""
    )
    return dict(
        signal=signal,
        market=panel.market.copy(),
        side=leg.buy,
        branch=leg.name,
        original_gate=old,
        mature_gate=mature,
        market_gate=gate,
        regime=regime,
        top_code=symbol,
        top_name=name,
        top_score=score,
        first_ma5=ma,
        momentum_pass=passed,
        conflicts=list(conflicts),
        reason=reason,
        funnel_counts=counts,
        funnel_stocks=[symbol + " " + name] if eligible else stocks,
    )


def remember(memory, day, signal):
    """每天推进一次。无机会的交易日也占用 20 日窗口，个股秩分只收录实际首名。"""
    recent = memory["recent"]
    amounts = memory["amounts"]
    check(not recent or recent[-1][0] < day, "首名历史不能包含当日或未来")
    check(not amounts or amounts[-1][0] < day, "成交额秩分混入当日或未来")
    if signal:
        check(
            day == signal["day"] and 0 < signal["amount"] < math.inf,
            "当晚有效首名字段异常",
        )
        amounts = [*amounts, [day, signal["amount"]]]
    return dict(
        recent=[*recent, [day, bool(signal)]][-cfg.ACTIVITY :],
        amounts=amounts[-cfg.RANK_SPAN :],
    )


def allocation(active, m1):
    check(math.isfinite(m1) and abs(m1) <= 100 + cfg.POINT_EPS, "M1 越界")
    # 先判断前 20 日，再判断 M1。接近零的浮点尾差不能翻转 90 个百分点。
    return cfg.WEIGHT_HIGH if not active or m1 < -cfg.POINT_EPS else cfg.WEIGHT_LOW


def quota(terms, history, atr5, rank, cut):
    """倍率在波幅、成交额、减半三步分别按减仓档取偶，不能只在最后舍入。"""
    check(
        len(history) <= cfg.WINDOW
        and abs(rank) <= 1
        and (atr5 is None or 0 <= atr5 < math.inf),
        "预算输入无效",
    )
    growth = (
        math.prod(1 + r for _, r in history) if len(history) == cfg.WINDOW else None
    )
    check(growth is None or math.isfinite(growth) and growth > 0, "已平仓复利异常")
    base = (
        cfg.REDUCED_BP if growth is not None and growth < 1 - cfg.EPS else cfg.BUDGET_BP
    )
    ratio = min(1.5, max(0.5, atr5 / cfg.ATR_TARGET)) if atr5 is not None else 1.0
    vol = round(min(1.25, 1 + cfg.SLOPE * (ratio - 1)) * 2500) / 2500
    adj = round(min(1.25, vol * (1 + terms.tilt * rank)) * 2500)
    if cut:
        adj = round((adj / 2500) * 0.5 * 2500)
    bp = min(cfg.MAX_BP, base * adj // 2500)
    return dict(
        base_bp=base,
        bp=bp,
        volume_multiplier=vol,
        multiplier=adj / 2500,
        closed=len(history),
        compound=None if growth is None else growth - 1,
    )


def propose(book, signal, regime, memory, blocked=""):
    """先算资格和本侧比例，确认有下单且全部空仓才重分本金。买单不使用另一侧回款。"""
    active = any(x[1] for x in memory["recent"])
    info = dict(
        prior20=active,
        rank=0.0,
        samples=len(memory["amounts"]),
        reset=False,
        fast_pct=None,
        sides={},
    )
    held = {p["wallet"] for p in book["positions"]}
    occupied = {p["code"] for p in book["positions"]}
    if signal:
        check(
            all(day < signal["day"] for day, _ in memory["amounts"] + memory["recent"]),
            "首名回看期混入当前或未来",
        )
        info["rank"] = market.rank(
            [x[1] for x in memory["amounts"]] + [signal["amount"]],
            cfg.RANK_MIN,
            cfg.RANK_SPAN,
        )
    accepted = []
    for w in cfg.SIDES:
        desc = info["sides"][w] = {}
        if not signal:
            desc["reason"] = blocked or "没有有效首名"
            continue
        t = cfg.TERMS[w][signal["side"]]
        hist = book["wallets"][w]["history"][str(signal["side"])]
        desc.update(quota(t, hist, signal["atr5"], info["rank"], regime["cut"]))
        reason = blocked or (
            "K 风险拦截新增"
            if regime["skip"]
            else "该股仍有持仓"
            if signal["code"] in occupied
            else "本侧仍有持仓"
            if w in held
            else "本侧预算不足 5%"
            if desc["bp"] < cfg.MIN_BP
            else ""
        )
        desc.update(reason=reason or "待晨核", cap_bp=-t.discount)
        if not reason:
            accepted.append(w)
    if accepted and not held:
        pct = allocation(active, regime["m1"])
        free = book["nav"]
        left = free * (pct * 0.01)
        book["wallets"][cfg.FAST]["cash"] = left
        book["wallets"][cfg.SLOW]["cash"] = free - left
        info.update(reset=True, fast_pct=pct)
    orders = []
    for w in accepted:
        a = book["wallets"][w]
        desc = info["sides"][w]
        t = cfg.TERMS[w][signal["side"]]
        budget = a["cash"] * desc["bp"] / 10_000
        check(0 < budget <= a["cash"], "本侧买单预算超出现金")
        orders.append(
            dict(
                wallet=w,
                code=signal["code"],
                name=signal["name"],
                signal=signal["day"],
                side=signal["side"],
                branch=signal["branch"],
                cap_bp=-t.discount,
                budget=budget,
                bp=desc["bp"],
                a0=signal["a0"],
                terms=asdict(t),
                group=signal["group"],
            )
        )
    return orders, info


def finish(decision, book, memory, day):
    signal = decision["signal"]
    orders, allocation = propose(
        book, signal, decision["regime"], memory, decision["reason"]
    )
    decision["funnel_counts"]["final"] = int(bool(orders))
    counts = decision["funnel_counts"]
    check(
        list(counts) == list(LABELS)
        and list(counts.values()) == sorted(counts.values(), reverse=True),
        "GH45 选股漏斗不连续",
    )
    decision.update(
        orders=orders,
        allocation=allocation,
        has_buy=bool(orders),
        has_sell=any(x["trigger"] for p in book["positions"] for x in p["pieces"]),
        code=orders[0]["code"] if orders else "",
        name=orders[0]["name"] if orders else "",
        memory=remember(memory, day, signal),
        reason=decision["reason"]
        or ("待次晨核验" if orders else "两侧均无可用开仓资格"),
        funnel_last=next((k for k in reversed(counts) if counts[k]), None),
    )
    return decision

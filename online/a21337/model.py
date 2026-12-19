"""A21337 限价版收盘引擎。按交易日截断输入，特征序号与研究面板的 36 列契约相同。"""

from __future__ import annotations

from dataclasses import dataclass
import numpy as np
import pandas as pd

from config import a21337 as cfg
from engine.a21337_peer import graph, local_groups, peer_features
from .provider import check, sentiment


@dataclass(frozen=True)
class Panel:
    day: str
    codes: np.ndarray
    names: np.ndarray
    features: np.ndarray
    valid: np.ndarray
    members: np.ndarray
    market: dict
    factor_volume_ratio: float | None = None
    recent_valid: np.ndarray | None = None


def session_sum(values, active):
    """按当日有效代码顺序汇总。无效占位列不能改变浮点求和次序。"""
    return np.asarray(
        [
            row[mask].sum(dtype=np.float64)
            for row, mask in zip(values, active, strict=True)
        ]
    )


def build(cal, raw, master, limits, *, diagnostics=False, anchors=None):
    """取 T−40 至 T−1 的超额收益建图。T 的涨跌只参与同伴表现、市场门和个股打分。"""
    days = cal["sessions"][-cfg.HISTORY_DAYS :]
    check(
        list(raw) == days
        and len(days) == cfg.HISTORY_DAYS
        and days == sorted(set(days))
        and days[-1] == cal["day"],
        "行情日期范围与交易日历不匹配",
    )
    check(
        master.index.is_unique and master.index.is_monotonic_increasing,
        "主板代码必须唯一且升序",
    )
    codes = master.index.to_numpy()
    frames = []
    for d, frame in raw.items():
        check(frame.day.eq(d).all() and frame.index.is_unique, d + " 行情错日或重复")
        frames.append(frame.reindex(codes))

    def stack(field):
        return np.stack([f[field].to_numpy(float) for f in frames])

    close, op, hi, lo, ref, amount, pct, factor, upper, lower = map(
        stack,
        (
            "close",
            "open",
            "high",
            "low",
            "pre_close",
            "amount",
            "pct_chg",
            "adj_factor",
            "up_limit",
            "down_limit",
        ),
    )
    priced = np.isfinite(close)
    check(
        not np.any(priced ^ np.isfinite(op))
        and not np.any(
            priced
            & ~(
                np.isfinite(hi + lo + ref + amount + pct + factor)
                & (amount > 0)
                & (factor > 0)
                & (ref > 0)
                & (lo > 0)
                & (hi >= np.maximum(close, op))
                & (lo <= np.minimum(close, op))
            )
        ),
        "主板日行情、复权因子或价格范围异常",
    )
    halted = stack("halted") == 1
    st = stack("st") == 1
    st[-1] |= master.name.str.contains("ST|退", case=False).to_numpy()
    offset = len(cal["sessions"]) - len(days)
    listed = (
        np.searchsorted(np.array(cal["sessions"]), master.list_date.to_numpy()) - offset
    )
    i = np.arange(len(days))[:, None]
    ended = master.delist_date.ne("").to_numpy() & (
        np.array(days)[:, None] >= master.delist_date.to_numpy()
    )
    seasoned = i >= listed + cfg.LISTED_MIN_DAYS
    suitable = ~st & ~ended & seasoned
    check(
        not np.any(suitable[-1] & ~priced[-1] & ~halted[-1]),
        "主板有未解释的当日缺价，需复核停牌",
    )
    available = suitable & priced
    bounded = (
        np.isfinite(upper + lower)
        & (upper > lower)
        & (lower > 0)
        & (upper < 99999)  # 无涨跌停日的占位上限可能被数据源整取为 1,000,000 元
    )
    check(
        not np.any(available[-1] & ~np.isfinite(upper[-1] + lower[-1])),
        "有效股票缺价格上下限",
    )
    adj = close * factor
    marks = pd.DataFrame(adj.copy())
    if anchors:
        from .anchors import required, validate

        validate(required(cal, raw, master), anchors, days[0], master)
        for symbol, row in anchors.items():
            # 仅盯市收益可用停牌前价。adj、均线、突破基准和成交均保留原始空缺。
            marks.iat[0, master.index.get_loc(symbol)] = (
                row["close"] * row["adj_factor"]
            )
    mark = marks.ffill().to_numpy()
    check(
        not (suitable[-42] & ~np.isfinite(mark[-42])).any(),
        "长停牌导致建图起始日缺盯市基准，需扩展行情预热",
    )
    ret = np.full_like(mark, np.nan)
    ret[1:] = mark[1:] / mark[:-1] - 1
    ret[ended] = -1
    prior = np.zeros_like(available)
    prior[1:] = suitable[:-1] & np.isfinite(mark[:-1]) & np.isfinite(ret[1:])
    avg = session_sum(ret, prior) / np.maximum(1, prior.sum(axis=1))
    excess = np.where(available, 100 * (ret - avg[:, None]), np.nan)
    peers, rho = graph(excess[-41:-1])
    groups, info = local_groups(peers[None], rho[None])
    check(not (groups[0] == np.arange(len(codes))[:, None]).any(), "同群包含自身")
    usable = available & bounded & np.isfinite(ret)
    valid = usable[-1] & ~halted[-1]
    check(
        (usable[-41:].sum(axis=1) >= 2300).all() and valid.sum() >= 2300,
        "主板有效报价覆盖不足",
    )
    # 明确保留缺失值。停牌只可延续盯市估值，均线和区间极值须有完整的原始窗口。
    x = np.full((len(codes), 36), np.nan, dtype=np.float32)
    x[:, 0] = pct[-1]

    def ratio(a, b):
        return (a / b - 1) * 100

    with np.errstate(invalid="ignore", divide="ignore"):
        for pos, w in enumerate((3, 5, 10, 20), 1):
            x[:, pos] = ratio(adj[-1], adj[-1 - w])
        x[:, 5] = ratio(close[-1], op[-1])
        width = hi[-1] - lo[-1]
        x[:, 6] = np.where(width > 1e-10, (close[-1] - lo[-1]) / width, 0.5)
        x[:, 7] = amount[-1] / 100000
        x[:, 8] = close[-1]
        x[:, 9] = amount[-1] / amount[-6:-1].mean(axis=0)
        for n, col in ((5, 12), (20, 14)):
            # 只依赖指定窗口。消除几乎等于零时浮点加法顺序造成的“虚假站上”。
            offset_pct = ratio(adj[-1], adj[-1 - n : -1].mean(axis=0))
            x[:, col] = np.where(np.abs(offset_pct) <= cfg.MA_ZERO_TOL, 0, offset_pct)
        x[:, 15] = ratio(adj[-1], (hi[-11:-1] * factor[-11:-1]).max(axis=0))
        x[:, 19] = ratio(adj[-2], adj[-6])
    x[~np.isfinite(x)] = np.nan
    x[:, 24:28] = info[0]
    x[:, 26] = np.nan  # 两条规则均不用五日前群稳定度，不伪造历史值。
    peer_features(x[None], groups, valid[None])
    mask = usable[-1]
    amounts = session_sum(amount[-11:], usable[-11:])
    market = sentiment(raw[cal["day"]], limits)
    market.update(
        above20=float(np.mean(x[mask, 14] > 0)),
        advance=float(np.mean(pct[-1, mask] > 0)),
        market_vol=float(amounts[-1] / amounts[-11:-1].mean()),
        market_size=int(mask.sum()),
    )
    if not diagnostics:
        return Panel(
            days[-1], codes, master.name.to_numpy(), x, valid, groups[0], market
        )
    # 离线特征核对需另算剔除盘初停牌后的市场成交额。正式市场门沿用当日可报价样本，前述比率只供研究复核。
    factor_amount = (
        np.where(usable & ~halted, (amount / 100000.0).astype(np.float32), 0.0)
        .astype(np.float64)
        .sum(axis=1)
    )
    ratio_active = float(factor_amount[-1] / factor_amount[-11:-1].mean())
    return Panel(
        days[-1],
        codes,
        master.name.to_numpy(),
        x,
        valid,
        groups[0],
        market,
        ratio_active,
        (usable & ~halted)[-5:],
    )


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
            market["sentiment"] >= cfg.SENTIMENT_MIN
            and market["limit_up"] >= cfg.LIMIT_UP_MIN
        )
    return cfg.BREAKOUT, bool(
        market["market_vol"] > cfg.AMOUNT_RATIO and market["advance"] > cfg.ADVANCE_MIN
    )


def _rank_parts(features, eligible, leg, *, select=True):
    """返回分支过滤各层掩码、分数和第一名，供选股与分层漏斗共用同一实现。"""
    # 门槛在特征存储精度上比较。先把 float32 特征升到 double、再直接比
    # 十进制常量，会把恰好 0.7 的成交额判小，把恰好 1.10 的成交额比判大。
    # 得分和排序仍按原来的双精度运算，以免改变原有排序。
    threshold = (
        features.dtype.type if np.issubdtype(features.dtype, np.floating) else float
    )
    v = features.astype(np.float64, copy=False)
    r, r5, body, loc, vol, ma, prev = v[:, [0, 2, 5, 6, 9, 12, 19]].T
    strength, g1, g3, g5, g20, breadth = v[:, [25, 28, 29, 30, 32, 33]].T
    base = (
        eligible
        & (v[:, 7] >= threshold(leg.min_amount))
        & (v[:, 8] > 2)
        & (threshold(-9.8) < r)
        & (r < threshold(9.8))
        & np.isfinite(v[:, [2, 4, 5, 9]]).all(axis=1)
    )
    grouped = (g1 > 0) & (breadth >= 0.5)
    shape = (
        (r > threshold(leg.min_gain))
        & (loc > threshold(leg.min_location))
        & (prev < threshold(leg.max_prev))
    )
    if leg == cfg.LEADER:
        grouped &= (strength >= 0.5) & (g3 > 0)
        shape &= (body > 1) & (ma > 0)
        score = (
            2 * loc
            + np.minimum(4, vol)
            + 0.35 * body
            + 2 * strength
            + breadth
            + 0.2 * g1
        )
    else:
        check(leg == cfg.BREAKOUT, "未知买入规则")
        base &= v[:, 8] >= 3
        shape &= (vol > threshold(1.1)) & (v[:, 15] > 0) & (ma > 1)
        score = -r5 + 0.75 * r + loc + np.nan_to_num(g5) + 0.2 * np.nan_to_num(g20)
    pool = base & grouped & shape & np.isfinite(score)
    # 市场门关闭时保留条件池的规模和名单，但不产生首名。按代码升序赋列，平分取第一列。
    best = (
        int(np.argmax(np.where(pool, score, -np.inf))) if select and pool.any() else -1
    )
    return (
        best,
        float(score[best]) if best >= 0 else None,
        {
            "liquid": int(base.sum()),
            "group": int((base & grouped).sum()),
            "technical": int(pool.sum()),
        },
        {"liquid": base, "group": base & grouped, "technical": pool},
    )


def rank(features, eligible, leg):
    """在全池同一风险掩码内打分。最高分相同取代码顺序最前者。"""
    best, value, counts, _ = _rank_parts(features, eligible, leg)
    return best, value, counts


def price_conflicts(panel, reference, low, high, lower, upper):
    """仅检查当日基础池。核验证券本身的价格上下限，不用固定 10% 推断 ST 资格。"""
    bad = panel.valid & (
        (low < lower - 0.001)
        | (high > upper + 0.001)
        | (reference <= lower)
        | (reference >= upper)
    )
    return tuple(str(x) for x in panel.codes[bad])


def decide(
    panel, blocked, account, *, conflicts=(), history=None, historical_gate=False
):
    """返回可发布信号和逐级漏斗。风险在排名前剔除，持仓时不产生新买单。"""
    from . import portfolio as pf, sizing

    owned = pf.validate(account)
    check(len(owned) <= 1, "单仓账户出现多个持仓，需核对")
    position = account["positions"][0] if owned else None
    leg, gate = branch(panel.market)
    allowed = panel.valid & ~np.isin(panel.codes, list(blocked))
    # v4 首跑日 20261217 是生效日前的一次性兼容运行，必须使用 v4 规则；
    # 旧的 v3 replay 不传 history，仍按 v3 处理。
    current = panel.day >= cfg.EFFECTIVE or (
        panel.day == cfg.FIRST_RUN and history is not None
    )
    cap = leg.cap if current else cfg.cap(panel.day, leg)
    bp, rolling = cfg.BUDGET_BP, None
    # 17、18 日旧档把门前试算写进了规则说明。只读回放重建该数值，
    # 它不能产生候选、通过动量门或出现在当日的执行提示中。
    check(
        not historical_gate or panel.day in (cfg.FIRST_RUN, cfg.EFFECTIVE),
        "门前诊断仅供旧档回放",
    )
    raw_idx, score, _, masks = _rank_parts(
        panel.features, allowed, leg, select=gate or historical_gate
    )
    idx = raw_idx if gate else -1
    if idx < 0:
        score = None
    first_ma5 = None
    if raw_idx >= 0 and np.isfinite(panel.features[raw_idx, 12]):
        first_ma5 = float(panel.features[raw_idx, 12])
    if current:
        sizing.validate(history, panel.day, account)
        bp, rolling = sizing.budget(history, leg.buy)
    # None 表示没有实施复核。无候选和平台突破均不能被显示为动量不通过。
    passed = (
        sizing.momentum_pass(leg.buy, first_ma5)
        if current and idx >= 0 and leg == cfg.LEADER
        else None
    )
    survivor = idx >= 0 and passed is not False
    amount = pf.budget(account, 1, 0, bp)
    buy = bool(
        not conflicts
        and position is None
        and survivor
        and amount > 0
        and cfg.STATUS == "active"
    )
    reason = (
        "已有持仓"
        if position
        else "价格范围冲突，暂停新买"
        if conflicts
        else "市场门未通过"
        if not gate
        else "无合格股票"
        if idx < 0
        else f"领涨首名相对前五日均价涨幅不足 {cfg.MOMENTUM_MIN:g}% 或缺值，不递补"
        if passed is False
        else "暂停新买，保留原有持仓规则"
        if cfg.STATUS != "active" or amount <= 0
        else "只保留同群首选，待次晨复核"
    )
    # 决策、各层数量和最后一层的实股名单来自同一批掩码。空池没有最后非零层。
    empty = np.zeros_like(panel.valid, dtype=bool)
    ranking_mask = empty.copy()
    if idx >= 0:
        ranking_mask[idx] = True
    layer_masks = {
        "base": panel.valid,
        "allowed": allowed,
        **masks,
        "market": masks["technical"] if gate else empty,
        "ranking": ranking_mask,
        "momentum": ranking_mask if survivor else empty,
        "final": ranking_mask if buy else empty,
    }
    layer_counts = {key: int(mask.sum()) for key, mask in layer_masks.items()}
    last = next((k for k in reversed(layer_counts) if layer_counts[k]), None)
    stocks = [
        f"{panel.codes[i]} {panel.names[i]}"
        for i in np.flatnonzero(layer_masks[last] if last else empty)
    ]
    # 保持原始七项字段契约，再由排序层和动量层补齐九步数量。
    funnel = {
        k: value
        for k, value in layer_counts.items()
        if k not in ("ranking", "momentum")
    }
    result = dict(
        market=panel.market.copy(),
        orders=[],
        rule_text=(
            f"{leg.name}，仅收盘空仓预留 {bp / 10000:.0%}。次晨按{cfg.price_text(cap)}限价，"
            f"买入日计第 1 日，持有满 {leg.hold} 日"
            + (f"或收盘回撤达 {leg.trail}%" if leg.trail else "")
            + "发出退出信号，次晨起挂当日跌停价，未成交延续。"
        ),
        market_gate=gate,
        side=leg.buy,
        branch=leg.name,
        hold_days=leg.hold,
        entry_cap_bp=cap,
        exit_rule=leg.sell,
        has_buy=buy,
        has_sell=bool(position and position["exit_reason"]),
        code=str(panel.codes[idx]) if buy else "",
        name=str(panel.names[idx]) if buy else "",
        rank_score=score if buy else None,
        reason=reason,
        funnel_counts=funnel,
        funnel_ranking=layer_counts["ranking"],
        funnel_momentum=layer_counts["momentum"],
        top_code=str(panel.codes[idx]) if idx >= 0 else "",
        top_name=str(panel.names[idx]) if idx >= 0 else "",
        top_score=score,
        momentum_pass=passed,
        funnel_last=last,
        funnel_stocks=stocks,
    )
    if current:
        rows = history[str(leg.buy)]
        count_text = (
            f"满 {cfg.WINDOW} 笔，复合收益 {rolling:.2%}"
            if rolling is not None
            else f"已平 {len(rows)}/{cfg.WINDOW} 笔"
        )
        result.update(
            history=history, budget_bp=bp, rolling_return=rolling, first_ma5=first_ma5
        )
        result["rule_text"] += f"本分支{count_text}。"
        if leg == cfg.LEADER and idx < 0 and not historical_gate:
            result["rule_text"] += (
                f"仅对通过市场门的首名复核前五日均价乖离≥{cfg.MOMENTUM_MIN:g}%，本日无排序候选。"
            )
        elif leg == cfg.LEADER:
            actual = f"{first_ma5:.4f}%" if first_ma5 is not None else "无有效数值"
            result["rule_text"] += (
                f"首名收盘相对前五日均价须达 {cfg.MOMENTUM_MIN:g}%，本日{actual}，不递补。"
            )
    if current and position:
        # 当日选股分支与持仓原分支可能不同。计划页不能用新分支的退出规则解释旧仓。
        hold, trail, _, _ = position["exit"]
        result["rule_text"] = (
            f"今日选股分支为{leg.name}，已有持仓，不新增预留。原持仓按{position['branch']}，"
            f"买入日计第 1 日，持有满 {hold} 日"
            + (f"或收盘回撤达 {trail}%" if trail else "")
            + "发出退出信号，次晨起挂当日跌停价，未成交保留原待卖。"
        )
    if conflicts:
        result["warning"] = (
            "主板行情超出标记的价格范围，暂停新买并核对复牌及无涨跌停日 "
            + " ".join(conflicts[:6])
        )
    if buy:
        result["orders"].append(
            dict(
                code=result["code"],
                name=result["name"],
                branch=leg.name,
                budget=amount,
                cap_bp=cap,
                exit=cfg.exit_terms(leg),
                offer=list(cfg.OFFER),
            )
        )
        result["factors"] = {
            key: float(panel.features[idx, col])
            if np.isfinite(panel.features[idx, col])
            else None
            for col, key in enumerate(
                "r1 r3 r5 r10 r20 body loc amount price vol5 _ _ ma5 _ ma20 high10 _ _ _ prev5 _ _ _ _ n strength _ core g1 g3 g5 g10 g20 breadth".split()
            )
            if key != "_"
        }
    return result

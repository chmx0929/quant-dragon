"""按股票信号和成交延迟预制可逐日复核的价格、退出状态。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
from numba import njit, prange

from research.p01.roles import policy
from research.p01.roles.capture import LENGTH
from research.p01.roles.conditioned import GATES, admit

from .peers import load_panel, prepare
from .settings import END, OUT, SCREEN, START, TRAIN, require
from .themes import rolling


def ordinary(p):
    a = pd.DataFrame(p.adj)
    ma = a.rolling(5, min_periods=3).mean().shift(1).to_numpy()
    v = pd.DataFrame(p.amount).rolling(5, min_periods=1).mean().shift(1).to_numpy()
    dump = (p.pct < 0) & (p.amount > v * 1.5)
    # 比较值等于均线时排除浮点舍入引入的假跌破。
    brk = p.adj < ma - 1e-12
    return (
        dump.astype(np.int8)
        + 2 * brk.astype(np.int8)
        + 4 * lost(p.adj, (5, 10, 20)).astype(np.int8)
    )


def lost(values, spec=(5, 20, 60)):
    a, b, c = (rolling(values, i, lag=0) for i in spec)
    bull = (a > b + 1e-12) & (b > c + 1e-12)
    return np.roll(bull, 1, axis=0) & ~bull & np.isfinite(c)


def assets():
    p, base = load_panel()
    df = pd.read_parquet(OUT / "universe.parquet")
    days = pd.read_csv(OUT / "market_days.csv", dtype={"day": str})
    begin, stop = p.pos[START], p.pos[END] + 1
    require(
        len(days) == stop - begin and days.day.tolist() == p.days[begin:stop],
        "日历不符",
    )
    ok = (
        p.bounded
        & ~p.halted
        & (p.open >= p.floor - 1e-8)
        & (p.open <= p.ceiling + 1e-8)
        & np.isfinite(p.open)
        & (p.open > 0)
    )
    offer = ok & (p.open > p.floor + 1e-8)
    bid = ok & p.valid & (p.open < p.ceiling - 1e-8) & (p.pre_close > 0)
    require(
        np.max(np.abs(p.open[bid] * 100 - np.rint(p.open[bid] * 100))) < 1e-6,
        "开盘非分报价",
    )
    # 报价为分时，开盘价 < 向上取整到分的上界，等价于开盘价严格小于未取整上界。
    gap = np.full_like(p.open, 99999.0)
    gap[bid] = np.round((p.open[bid] / p.pre_close[bid] - 1) * 10000, 8)
    invalid = np.arange(stop, dtype=np.int32)[:, None]
    nextsell = np.minimum.accumulate(
        np.where(offer[:stop], invalid, stop)[::-1], axis=0
    )[::-1].copy()
    lag = np.zeros(len(p.days))
    lag[begin + 1 : stop] = days.score.to_numpy()[:-1]
    protect = (lag > 95) & (p.index >= rolling(p.index[:, None], 7)[:, 0])
    trouble = (p.close <= p.floor + 1e-8) & p.bounded
    distress = (rolling(trouble, 3, "sum", 0) >= 2) | (p.close < 3)
    return SimpleNamespace(
        p=p,
        base=base,
        df=df,
        begin=begin,
        stop=stop,
        cuts=np.array([p.pos[TRAIN], p.pos[SCREEN]], np.int32),
        gap=gap,
        sell=nextsell,
        protect=protect,
        ordinary=ordinary(p),
        distress=distress,
        original=lost(np.load(OUT / "industry_close.npy").T),
        business=lost(np.load(OUT / "concept_close.npy")),
    )


def with_book(a, book):
    a.obs = prepare(a.p, a.base, a.df, book)
    a.book = book


def universe(a, mode):
    d = a.df
    if mode.startswith("joint"):
        return pd.read_parquet(OUT / f"chosen_{a.book}_{mode}.parquet")
    if mode == "online":
        q = d.loc[d.online, ["sid", "ogain", "ostrength", "orising"]].copy()
        q.columns = ["k", "gain", "strength", "rising"]
        return q
    if mode == "active":
        keep = a.obs.rel[:, 0] >= 0
        q = pd.read_parquet(OUT / "chosen_replace.parquet")
        return q[keep[q.index]]
    if mode == "overlay":
        q = universe(a, "online")
        return q[q.index.isin(universe(a, "bull").index)]
    return pd.read_parquet(OUT / f"chosen_{mode}.parquet")


def stock0(d):
    return (
        ((d["align"] & 1) > 0)
        & ((d["cross"] & 1) > 0)
        & d.setup
        & (d.amount >= 1)
        & (d.mv <= 800)
        & (d.score >= 40)
        & (d["count"] >= 50)
    )


@njit(cache=True)
def ranking(signals, pct, rel, flags, flow, risks, extra):
    scores = np.empty((14, len(pct)))
    allowed = np.zeros((2, 31, len(pct)), np.bool_)
    for i in range(len(pct)):
        t, j = signals[i]
        f = flags[i, 0]
        for k in range(14):
            scores[k, i] = policy.pool_key(k, rel[i, 1], f, flow[i, 0])
        for k in extra:
            # 附加条件与涨幅上下界分开，13 号的 6% 支持分界保留。
            allowed[0, k, i] = admit(k, min(9.5, pct[i]), f, risks[t, j], 0.0)
        for k in range(31):
            allowed[1, k, i] = policy.initial_buy(k, pct[i], f, risks[t, j])
    return scores, allowed


def tape(a, mode, stock=False):
    p = a.p
    q = universe(a, mode).sort_index()
    d = a.df.loc[q.index].join(q)
    if not stock:
        d = d[stock0(d)]
    d = d[d["tail"].isna() | (d["tail"] <= (1.5 if stock else 0.75))]
    idx = d.index.to_numpy()
    signals = np.ascontiguousarray(d[["t", "j"]].to_numpy(np.int32))
    t, j = signals.T
    require(
        (np.diff(t) >= 0).all() and (t >= a.begin).all() and (t < a.stop).all(),
        "信号越界",
    )
    pct = d.pct.to_numpy()
    gain = d.gain.to_numpy()
    strength = d.strength.to_numpy()
    require(np.isfinite(gain).all() and np.isfinite(strength).all(), "无效排序值")
    sorts = np.array(
        [
            np.lexsort((j, -gain, pct, -strength, t)),
            np.lexsort((j, -gain, t)),
            np.lexsort((j, -gain, -strength, t)),
            np.lexsort((j, -gain, -d.rising.to_numpy(), t)),
        ],
        np.int32,
    )
    flags = a.obs.flags[idx]
    flow = a.obs.flow[idx]
    rel = a.obs.rel[idx]
    if mode.startswith("joint"):
        require(
            np.array_equal(d.wave, rel[:, 0])
            and np.array_equal(d.age, rel[:, 2])
            and (d.other_n >= 1).all()
            and (d.other != d.code).all(),
            "同一行情复核失败",
        )
        if mode != "joint_cap":
            require((d.direct | (d.leader & (d.intro_kw != ""))).all(), "缺业务证据")
    scores, allowed = ranking(
        signals, pct, rel, flags, flow, a.distress, np.array(GATES)
    )
    confirm = policy.decisions(
        signals, flags, p.mark, p.aopen, p.adj, p.valid, policy.DELAY
    )
    gaps = np.stack([a.gap[t + u, j] for u in (1, 2, 3)], axis=1)
    matrix = d[
        ["align", "cross", "volume", "amount", "mv", "tail", "score", "count"]
    ].to_numpy(float)
    k = d.k.to_numpy(np.int32)
    sec = a.original if mode in ("online", "overlay") else a.business
    offsets = np.arange(1, LENGTH + 3)
    di = np.minimum(t[:, None] + offsets, a.stop - 1)
    ordinary = a.ordinary[di, j[:, None]] + 8 * sec[di, k[:, None]].astype(np.int8)
    buy_args = (
        signals,
        pct,
        sorts,
        scores,
        allowed,
        confirm,
        gaps,
        policy.DELAY,
        np.ascontiguousarray(matrix),
        a.stop,
        stock,
    )
    return SimpleNamespace(
        a=a,
        mode=mode,
        df=d,
        signals=signals,
        flags=flags,
        rel=rel,
        ordinary=ordinary,
        buy_args=buy_args,
        stock=stock,
    )


@njit(cache=True)
def plan_one(
    buy,
    signals,
    pct,
    sorts,
    scores,
    allowed,
    confirm,
    gaps,
    delays,
    matrix,
    stop,
    stock,
):
    pool, gate, rank = int(buy[0]), int(buy[1]), int(buy[2])
    low, high, legacy = buy[3], buy[4], int(buy[6])
    plan = np.full(stop, -1, np.int32)
    best = -1e9
    prev = -1
    for i in sorts[rank]:
        t = signals[i, 0]
        if t != prev:
            prev = t
            best = -1e9
        if not allowed[legacy, gate, i] or scores[pool, i] <= -1e9:
            continue
        if not legacy and not low < pct[i] <= high:
            continue
        if stock:
            r = matrix[i]
            if not int(r[0]) & (1 << int(buy[7])) or not int(r[1]) & (1 << int(buy[8])):
                continue
            if r[2] <= buy[9] or r[3] < buy[10] or r[4] > buy[11] or r[5] > buy[12]:
                continue
            if r[6] < buy[13] or r[7] < buy[14]:
                continue
        # 通过该档其余门槛却缺尾盘数据，则整晚禁止新开。不能递补。
        if not np.isfinite(matrix[i, 5]):
            plan[t] = -2
            best = 1e30
        elif scores[pool, i] > best:
            plan[t] = i
            best = scores[pool, i]
    return plan


@njit(cache=True)
def next_fill(buy, plan, confirm, gaps, delays, stop, begin):
    gate = int(buy[1])
    lag = delays[gate]
    legacy = int(buy[6])
    limit = int(buy[5] * 100)
    nxt = np.full(stop + 1, -1, np.int32)
    # 反向编译单仓空仓起算的下一笔成交，候选顺序在读开盘前已固定。
    for d in range(stop - 2, begin - 1, -1):
        i = plan[d]
        if i < 0:
            nxt[d] = nxt[d + 1]
        elif d + lag + 1 < stop:
            cap = confirm[i, gate]
            if cap < 0:
                nxt[d] = nxt[d + max(lag, 1)]
            elif gaps[i, lag] < (cap if legacy else limit):
                nxt[d] = 3 * i + lag
            else:
                nxt[d] = nxt[d + lag + 1]
    return nxt[begin:]


@njit(cache=True, parallel=True)
def paths(buys, args, begin):
    result = np.empty((len(buys), args[9] + 1 - begin), np.int32)
    for h in prange(len(buys)):
        plan = plan_one(buys[h], *args)
        result[h] = next_fill(buys[h], plan, args[5], args[6], args[7], args[9], begin)
    return result


@njit(cache=True)
def trigger(spec, mask, peak, px, age, prof, protected, flag, bear, used):
    k, tr, h, pr, tp, sl = spec
    safe = protected and pr == 1
    trail = peak > 0 and px <= peak * (1 - tr / 100) + 1e-12 and not safe
    timeout = age >= h and not safe
    # 编号 23 原规则固定 +8/-5，改成参数化的普通退出和额外收盘止盈止损。
    why, used = policy.sell_now(
        0 if k == 23 else k, mask, trail, timeout, flag, safe, age, prof, bear, used
    )
    if not why and tp > 0 and (prof >= tp / 100 - 1e-10 or prof <= -sl / 100 + 1e-10):
        why = 4
    return why, used


@njit(cache=True)
def first_exit(
    spec, eid, signals, ordinary, flags, protect, adj, aopen, bear, nextsell, stop
):
    i, lag = eid // 3, eid % 3
    t, j = signals[i]
    enter = t + 1 + lag
    peak = 0.0
    used = False
    for u in range(lag + 1, min(stop - t, flags.shape[1])):
        day = t + u
        px = adj[day, j]
        if np.isfinite(px):
            peak = max(peak, px)
        profit = px / aopen[enter, j] - 1
        why, used = trigger(
            spec,
            ordinary[i, u - 1],
            peak,
            px,
            u - lag,
            profit,
            protect[day],
            flags[i, u],
            bear[day, j],
            used,
        )
        if why:
            return day, (nextsell[day + 1, j] if day + 1 < stop else stop), why
    if t + flags.shape[1] < stop:
        return -1, -1, -1
    return stop, stop, 0


def exit_args(x):
    a = x.a
    p = a.p
    return (
        x.signals,
        x.ordinary,
        x.flags,
        a.protect,
        p.adj,
        p.aopen,
        p.close < p.open,
        a.sell,
        a.stop,
    )

"""市场读数、买入条件和预算再按日期逐行独立构造，另在每个交易日截断账户行情。"""

from __future__ import annotations
from copy import copy
from itertools import product
from collections import deque
from statistics import fmean
import numpy as np
import pandas as pd
from research.board_v4_20261220.prices import master
from research.board_v4_20261220.anchored import short
from research.auction_v4_20261219.paper import mild
from research.auction_v4_20261219.paper_check import prepare
from research.regime_v4_20261219.policies import core
from .signals import V, H, S, MAIN, details
from .focus import series
from .market import CORE


def prefix(u, q):
    rows = []
    begin = u.days.searchsorted(MAIN)
    for tag, mode in product(
        (V, H, S, "C", "K", "Q", "D", "W", "split_price"), ("matched", "direct")
    ):
        item = q[tag]
        b, r, _ = item[1]
        full = b.run(MAIN, r, mode)
        pairs = 0
        error = 0.0
        for t in range(begin, len(u.days)):
            partial = short(item, t + 1)[1][0].run(MAIN, r, mode)
            previous = full[: len(partial)]
            if not np.array_equal(previous, partial):
                err = np.max(np.abs(previous - partial))
                assert err < 1e-10
                error = max(err, error)
            pairs += len(partial)
        rows.append(
            dict(tag=tag, mode=mode, days=len(full), compared=pairs, error=error)
        )
    return pd.DataFrame(rows)


def one_day(p, i, history, starts):
    """只访问价格面板的当日一行。连板梯队用连续交集，停牌、缺价或不再符合会切断。"""
    a = p.arrays
    ref, high, low, op, cap, lower = (
        a[key][i].astype(np.int64)
        for key in ("ref", "high", "low", "open", "ceil", "floor")
    )
    close = np.rint(p.f[i, :, 8].astype(float) * 100)
    seen = p.valid[i]
    assert (starts[seen] + 60 <= i).all()
    valid = (
        seen
        & (ref > 0)
        & (high <= cap)
        & (low >= lower)
        & (op > 0)
        & (low > 0)
        & (low <= close)
        & (close <= high)
    )
    valid &= (100 * (cap - ref) > 7 * ref) & (100 * (cap - ref) < 13 * ref)
    touch = (high == cap) & valid
    top = touch & (close == high)
    prior = history[-1] & valid
    upper = prior & history[-2]
    dbl = top & prior
    triple = top & upper
    layer = int(dbl.sum() + triple.sum() + (triple & history[-3]).sum())
    history.append(top)
    market = 100 * (close[valid] / ref[valid] - 1)
    excess = 100 * (close[prior] / ref[prior] - 1) - market.mean()
    damage = upper & (close <= ref * 95 // 100)
    val = np.array(
        [
            layer,
            round(excess.sum() * 1e6),
            touch.sum() - top.sum(),
            dbl.sum(),
            damage.sum(),
        ],
        dtype=np.int64,
    )
    n = np.array(
        [valid.sum(), prior.sum(), touch.sum(), prior.sum(), upper.sum()],
        dtype=np.int64,
    )
    return val, n


def rank(prices, w, h, i, num, den):
    if i + 1 < w:
        prices.append(np.full(5, np.nan))
    else:
        count = den[i - w + 1 : i + 1].sum(axis=0)
        z = num[i - w + 1 : i + 1].sum(axis=0) / np.maximum(count, 1)
        z[1] /= 1e6
        z[count < [1, 5, 5, 5, 2]] = np.nan
        prices.append(z.round(10))
    if i < h:
        return np.full(5, np.nan)
    last = prices[-1]
    prev = np.asarray(prices[-h - 1 : -1])
    base = np.isfinite(prev).sum(axis=0)
    points = ((prev < last).sum(axis=0) + (prev <= last).sum(axis=0)) / (
        2 * np.maximum(1, base)
    )
    points[(base * 3 < 2 * h) | ~np.isfinite(last)] = np.nan
    return np.where([True, True, False, True, False], 1.0 - points, points)


def score(m, weak):
    def part(x, lower, r):
        return min(100.0, max(0.0, 100.0 * ((x - lower) / (r - lower))))

    weighted = 0.40 * part(m.up / (m.up + m.down), 0.30, 0.70) + 0.25 * part(
        m["count"], 10.0, 110.0
    )
    total = 0.65
    if m["count"] + m.broken:
        weighted += 0.2 * part(m["count"] / (m["count"] + m.broken), 0.35, 0.90)
        total += 0.2
    if np.isfinite(weak).all():
        weighted += 0.15 * (100 * (1 - weak.mean()))
        total += 0.15
    return round(weighted / total)


def ratio(p, i, j, w, target, slope):
    """以股票列号访问最近 w 个交易日，独立于截面首名的编号映射。"""
    if i + 1 < w:
        return 1.0
    a = p.arrays
    numbers = []
    for t in range(i - w + 1, i + 1):
        ref, op, hi, lo = [int(a[f][t, j]) for f in ("ref", "open", "high", "low")]
        if not (ref > 0 and op > 0 and hi >= lo > 0 and p.f[t, j, 8] > 0):
            return 1.0
        numbers.append(100.0 * (max(hi, ref) - min(lo, ref)) / ref)
    r = min(1.5, max(0.5, fmean(numbers) / target))
    return min(1.25, 1.0 + slope * (r - 1))


def timing(p, u, q):
    assert np.array_equal(p.days, u.days)
    index = master()["stocks"]
    starts = np.array(
        [
            p.days.searchsorted(int(index[c][1]))
            if int(index[c][1]) >= p.days[0]
            else -9999
            for c in p.codes
        ]
    )
    frozen = deque([np.zeros(len(starts), bool)] * 3, maxlen=3)
    losses = deque(maxlen=3)
    n = len(p.days)
    windows = ((3, 120), (10, 120), (20, 240))
    prev = {pair: [] for pair in windows}
    ranks = {pair: np.zeros((n, 5)) for pair in windows}
    actions = {k: series(u, k) for k in (S, "K", "D", "Q", "P")}
    num = np.zeros((n, 5), np.int64)
    den = num.copy()
    codes = []
    days = details(u)
    for i, day in enumerate(p.days):
        num[i], den[i] = one_day(p, i, frozen, starts)
        for pair in windows:
            ranks[pair][i] = rank(prev[pair], *pair, i, num, den)
        lead = ranks[3, 120][i]
        r = ranks[20, 240][i]
        ten = ranks[10, 120][i]

        def hit(t):
            return (
                np.isfinite(r).all()
                and r[3] >= t - 1e-12
                and (r[1] >= t - 1e-12 or r[4] >= t - 1e-12)
            )

        weak = hit(0.8)
        skip = hit(0.7)
        vote = np.isfinite(ten).all() and (ten >= 0.8 - 1e-12).sum() >= 3
        assert (
            weak == actions["D"][i]
            and skip == actions["K"][i]
            and vote == actions["Q"][i]
        )
        m = u.m.iloc[i].copy()
        assert actions[S][i] == (i >= 4 and u.m.board.iloc[i - 4 : i + 1].sum() >= 60)
        v = p.valid[i] & np.isfinite(p.f[i, :, 7])
        losses.append(((v & (p.f[i, :, 0] < -5)).sum(), v.sum()))
        if day >= MAIN:
            assert u.a.calm[i] == mild(losses)
        m["score"] = score(m, lead)
        assert m["score"] == u.ratings["strength"][i], (
            day,
            m["score"],
            u.ratings["strength"][i],
        )
        m["board"] = np.nan
        x, _ = prepare(p, m, i)
        sid = int(u.books["strength"].p[i, 0])
        assert bool(sid) == bool(x)
        codes.append("" if not sid else u.a.x.stocks[abs(sid)])
        if not x:
            continue
        j, leader, _ = x
        assert p.codes[j] == codes[-1] and leader == (sid > 0)
        for k, reduced, cancel in [
            ("C", 1.0, False),
            ("K", 1.0, skip),
            ("D", 0.5 if weak else 1.0, False),
            ("Q", 0.25 if vote else 1.0, False),
            ("W", 1.0, skip),
        ]:
            order = q[k][1][0].p[i]
            assert int(order[0]) == (0 if cancel else sid)
            assert order[1] == (-50 if leader else 0) - (10 if k == "W" else 0)
            assert order[2] == (6 if leader else 4)
            assert order[3] == (0 if leader else (2 if k == "W" else 3))
            value = (
                ratio(p, i, j, 10, 3.0, 0.75)
                if k == "W"
                else ratio(p, i, j, 14, 4.0, 0.5)
            )
            amount = round(2500.0 * (round(2500.0 * value) / 2500.0 * reduced))
            assert abs(order[6] * 10000 - amount) < 1e-9 and order[5] == 2 * order[6], (
                day,
                k,
                value,
                order[6],
                amount,
            )
    np.testing.assert_array_equal(
        num, u.df[["layers", "excess", "z", "adv", "hurt"]].values
    )
    np.testing.assert_array_equal(
        den, u.df[["pool", "observed", "touch", "observed", "upper"]].values
    )
    for pair, z in ranks.items():
        np.testing.assert_allclose(
            z, u.tape.state(*pair), rtol=0, atol=1e-12, equal_nan=True
        )
        for idx, name in enumerate(CORE):
            days[f"{name}_w{pair[0]}_h{pair[1]}"] = z[:, idx]
    # 把旧情绪分与板高遮掉后重新生成计划，不能改变强度门首名或突破首名。
    check = copy(u.a.x)
    check.frame = check.frame.drop(columns=["board", "score", "m_height"])
    gate = (u.ratings["strength"] >= 70) & (u.m["count"].to_numpy() >= 80)
    np.testing.assert_array_equal(core(check, ag=gate), u.books["strength"].p)
    for k, v in actions.items():
        days["signal_" + k] = v
    days["stock"] = codes
    days["calm"] = u.a.calm
    days["atr14"] = u.atr["strength"]
    days["normal_D"] = np.where(days.stock.ne(""), q["D"][1][0].p[:, 5], np.nan)
    return days

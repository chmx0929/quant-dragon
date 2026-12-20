"""单日买入取消、卖出延续与共同的短暂穿价不成交枚举。全程按原价格规则逐日重放。"""

from __future__ import annotations

from itertools import product
import numpy as np
import pandas as pd

from research.board_v4_20261220.joint import simulate, vulnerable
from research.auction_v4_20261219.resilience import quick
from research.board_v4_20261220.accounts import daily
from .signals import G, R, V, H, S, B, MAIN
from .focus import series

NAMES = (V, H, S, B, "C", "K", "Q", "D", "P", "W", "W_fixed", "W_soft", "split_price")
FIELDS = ("gain", "dd", "w", "n", "win")


def singles(q):
    raw = []
    counts = []
    for start in (MAIN, G, R):
        base = {k: simulate(q[k], start, ()) for k in NAMES}
        days = q[V][0].days
        lo = days.searchsorted(start)
        result = {}
        for tag in NAMES:
            origin = base[tag]
            result[tag] = {}
            for side in (0, 2):
                for pos in np.flatnonzero(origin[:, 10 if side == 0 else 3]):
                    day = days[lo + pos]
                    failure = ((day, side),)
                    f = simulate(q[tag], start, failure, origin)
                    code = q[tag][0].x.stocks[abs(int(origin[pos, 13]))]
                    chk = quick(f)
                    details = {k: chk[k] for k in FIELDS}
                    result[tag][day, side] = details
                    raw.append(
                        dict(
                            start=start,
                            tag=tag,
                            day=day,
                            side=side,
                            code=code,
                            relative=f[-1, 0] / origin[-1, 0] - 1.0,
                            **details,
                        )
                    )
        for tag, bench in product(
            ("K", "Q", "D", "P", "W", "W_fixed", "W_soft", "split_price"), (V, S, "C")
        ):
            for side in (0, 2):
                dates = sorted(
                    {d for d, k in set(result[tag]) | set(result[bench]) if k == side}
                )
                pa = quick(base[tag])
                pb = quick(base[bench])
                pair = []
                for day in dates:
                    x = result[tag].get((day, side), pa)
                    y = result[bench].get((day, side), pb)
                    pair.append(
                        (
                            (1.0 + x["gain"]) / (1.0 + y["gain"]) - 1,
                            x["dd"] - y["dd"],
                            x["win"] - y["win"],
                        )
                    )
                z = np.array(pair)
                more = z[:, 0] > 1e-10
                safer = z[:, 1] < -1e-10
                counts.append(
                    dict(
                        start=start,
                        tag=tag,
                        base=bench,
                        side=side,
                        n=len(z),
                        original=(1 + pa["gain"]) / (1 + pb["gain"]) - 1,
                        better=more.sum(),
                        safer=safer.sum(),
                        both=(more & safer).sum(),
                        worst=z[:, 0].min(),
                        worst_day=dates[z[:, 0].argmin()],
                        best=z[:, 0].max(),
                        worst_dd_diff=z[:, 1].max(),
                    )
                )
    return pd.DataFrame(raw), pd.DataFrame(counts)


def branches(item, start, span, cache):
    """遇到可能失效的第一天才分叉。失效当日的原定委托与其之前的逐日账户完全一致。"""
    leaves = []
    tickets = {}

    def advance(tx, prev, shocks, answers):
        z = vulnerable(item, tx, start, prev, span, cache)
        if z is None:
            leaves.append((answers, quick(tx)))
            return
        d = z["day"]
        assert d > prev
        tickets[d, z["signal"], z["slot"]] = z
        advance(tx, d, shocks, {**answers, d: 0})
        missing = shocks + ((d, z["slot"]),)
        new = simulate(item, start, missing, tx)
        advance(new, d, missing, {**answers, d: 1})

    advance(simulate(item, start, ()), 0, (), {})
    return leaves, list(tickets.values())


def coupled(q, depth):
    data = []
    counts = []
    stats = []
    cache = {}
    keys = (V, H, S, "C", "K", "Q", "D", "P", "W", "W_fixed")
    for s, n in product((G, R), (3, 5)):
        dates = set()
        records = {}
        for tag in keys:
            leaves, bars = branches(q[tag], s, n, cache)
            records[tag] = leaves
            dates.update(r["day"] for r in bars)
            data.extend(dict(start=s, span=n, tag=tag, **r) for r in bars)
        days = sorted(dates)
        m = len(days)
        assert m < 18
        index = np.arange(2**m)
        fail = (index[None, :] >> np.arange(m)[:, None]) & 1
        bad = fail.sum(axis=0)
        scores = {}
        for tag, leaves in records.items():
            z = np.full((len(FIELDS), len(index)), np.nan)
            for plan, summary in leaves:
                match = np.ones(len(index), bool)
                for day, x in plan.items():
                    match &= fail[days.index(day)] == x
                assert np.isnan(z[:, match]).all()
                z[:, match] = np.array([summary[k] for k in FIELDS])[:, None]
            assert np.isfinite(z).all()
            scores[tag] = z
            # 全部保留与全部拒绝必须同时与另一套按日成交压力代码对应。
            for col, scene in ((0, "plain"), (-1, "five" if n == 5 else "three")):
                row = depth[
                    (depth.start == s) & (depth.tag == tag) & (depth.scene == scene)
                ]
                assert len(row) == 1
                np.testing.assert_allclose(
                    row[list(FIELDS)].to_numpy(float)[0], z[:, col], atol=1e-10
                )
        for tag, ref in product(("K", "Q", "D", "P", "W", "W_fixed"), (V, S, "C", "K")):
            if tag == ref:
                continue
            a = scores[tag]
            b = scores[ref]
            relative = (1 + a[0]) / (1 + b[0]) - 1
            more = relative > 1e-10
            safer = a[1] < b[1] - 1e-10
            win = a[4] >= b[4] - 1e-10
            counts.append(
                dict(
                    start=s,
                    span=n,
                    tag=tag,
                    base=ref,
                    dates=m,
                    calendar="|".join(map(str, days)),
                    cases=len(index),
                    better=more.sum(),
                    safer=safer.sum(),
                    both=(more & safer).sum(),
                    all3=(more & safer & win).sum(),
                    worst=relative.min(),
                    best=relative.max(),
                    max_dd=a[1].max(),
                    min_gain=a[0].min(),
                    max_gain=a[0].max(),
                )
            )
            for rate in (0.0, 0.01, 0.05, 0.10, 0.25, 0.5, 1.0):
                weights = rate**bad * (1 - rate) ** (m - bad)
                assert abs(weights.sum() - 1) < 1e-10
                stats.append(
                    dict(
                        start=s,
                        span=n,
                        tag=tag,
                        base=ref,
                        p=rate,
                        gain=a[0] @ weights,
                        benchmark=b[0] @ weights,
                        better=more @ weights,
                        all3=(more & safer & win) @ weights,
                    )
                )
    return pd.DataFrame(data), pd.DataFrame(counts), pd.DataFrame(stats)


def causality(u, q):
    """只恢复 K 一个信号，确认改变收益的机会来自何处。也只撤销 D 单笔减仓看其边际作用。"""
    rows = []
    for k in ("K", "Q", "D"):
        source = series(u, k)
        model = daily(q[k], G)
        cases = np.flatnonzero(
            source & (u.days >= G) & (u.books["strength"].p[:, 0] != 0)
        )
        for t in cases:
            x = source.copy()
            x[t] = False
            from .focus import candidate

            item = candidate(u, k, custom=x)
            nextday = daily(item, G)
            assert len(nextday) == len(model)
            same = nextday.loc[nextday.index < u.days[t]]
            np.testing.assert_array_equal(same, model.loc[same.index])
            alt = quick(nextday.to_numpy())
            rows.append(
                dict(
                    tag=k,
                    signal=u.days[t],
                    code=u.a.x.stocks[abs(int(u.books["strength"].p[t, 0]))],
                    executed=bool(
                        nextday.bought.shift(-1, fill_value=0).loc[u.days[t]]
                    ),
                    relative=nextday.nav.iat[-1] / model.nav.iat[-1] - 1,
                    own=bool(nextday.bought.loc[20260512]),
                    **alt,
                )
            )
    return pd.DataFrame(rows)


def run(u, q, depth):
    raw, summary = singles(q)
    tickets, counts, prob = coupled(q, depth)
    return dict(
        once=raw,
        shared_once=summary,
        thin=tickets,
        conditional=counts,
        likelihood=prob,
        toggle=causality(u, q),
    )

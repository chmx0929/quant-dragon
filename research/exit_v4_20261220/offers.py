"""扩展参数全集。突破按相同到期提价的代表与领涨重组，凡有交互都重新计算。"""

from __future__ import annotations

from itertools import product
from math import log, sqrt

import numpy as np
from numba import njit, prange

from research.duo_v4_20261220.kernel import assess

from . import design as d
from . import engine as e
from . import grid

PIN = "902348df04413613580141b2561f0956e9de5797a47999ce112a71c2576ba748"
LA = (0, 10, 25, 40, 50, 60, 75, 100, 125, 150, 200)
BR = (0, 5, 10, 15, 20, 25, 30, 50, 75, 100)
LIFT = ((0, 0), (10, 1), (25, 1), (25, 2), (40, 2), (60, 2), (80, 3))
LIFE = range(3, 11)
LIFE_B = range(2, 7)
TRAIL_B = (0, 1, 2, 3, 4, 6)
GROUP = ("fixed", "whole", "time", "trim", "mix")
ALLOCATION = (
    tuple((m, v, 4) for m, v in d.WEIGHTS)
    + tuple((50, v, n) for n in (2, 3, 5, 8) for v in (-25, -15, 15, 25))
    + tuple((x, v, 4) for x in (40, 60) for v in (-15, 15))
)


def anchor(arm):
    return d.template(arm, ("K", "W", "G")[arm])


def detail():
    for stop, take in product((0, 3, 5, 7, 9), (0, 5, 8, 12, 16, 20)):
        if stop or take:
            yield dict(stop=stop, take=take)
    for stop, lock, pull in product((0, 5, 8), (0, 4, 7, 10, 15), (2, 3, 5, 7, 10)):
        yield dict(stop=stop, lock=lock, pull=pull)
    for stop, lock, pull in product((0, 1, 1.5), (0, 1, 2), (0.5, 1, 1.5)):
        yield dict(stop=stop, lock=lock, pull=pull, scaled=1)
    for lock, stop in product((3, 6, 10), (0, 5)):
        yield dict(lock=lock, stop=stop, state=3)
    for first, win, loss in product(
        (25, 33, 50, 67, 75), (0, 3, 5, 8, 10, 12, 15), (0, 3, 5, 7)
    ):
        if win or loss:
            yield dict(win1=win, loss1=loss, first=first)
    for first, win, loss, cut, lock in product(
        (25, 50, 75), (4, 8, 12), (0, 4), (0, 6, 9), (0, 8)
    ):
        if cut or lock:
            yield dict(
                win1=win,
                first=first,
                loss1=loss,
                stop=cut,
                lock=lock,
                pull=4 if lock else 0,
            )
    for first, a, b in product((25, 33, 50), (3, 5, 8), (10, 15, 20)):
        yield dict(win1=a, win2=b, first=first, second=33 if first == 33 else 25)
    for first, win, loss, hard in product((25, 50, 75), (1, 1.5, 2), (0, 1), (0, 2)):
        yield dict(win1=win, loss1=loss, first=first, stop=hard, scaled=1)
    for first, day, markup in product((25, 33, 50, 67, 75), (1, 2, 3), range(2)):
        yield dict(first=first, day1=day, time_lift=markup)
    for first, mid, tail in product((25, 33, 50), (1, 2), (3, 4, 5)):
        yield dict(first=first, second=33 if first == 33 else 25, day1=mid, day2=tail)


def group(p):
    if not p.first:
        return 1 if any(p[8:]) else 0
    if any(p[8:12]) or p.state or (p.day1 and (p.win1 or p.loss1)):
        return 4
    return 2 if p.day1 else 3


def design(arm):
    orig = anchor(arm)
    choices = (
        "fixed",
        "stop4",
        "box",
        "trail4",
        "run",
        "even",
        "atr",
        "green",
        "weak",
        "twice",
        "quarter",
        "half5",
        "reduce",
        "mixed",
        "trailing",
        "atrHalf",
    )
    families = []
    seen = set()

    def add(x):
        if x in seen:
            return
        seen.add(x)
        families.append(x)

    for la, (up, wait), model in product(LA, LIFT, choices):
        add(
            tuple(
                orig._replace(
                    leader=la, lift=up, wait=wait, life=n, **d.models(n)[model]
                )
                for n in LIFE
            )
        )
    for la, params in product((25, 40, 50, 60, 75, 100), tuple(detail())):

        def create(n):
            p = dict(params)
            if "day1" in p:
                p["day1"] = min(n - 1, p["day1"])
            if "day2" in p:
                p["day2"] = min(n - 1, p["day2"])
                p["day1"] = min(p["day2"] - 1, p["day1"])
            return orig._replace(leader=la, life=n, **p)

        add(tuple(create(n) for n in LIFE))
    leaders = list(dict.fromkeys(x for a in families for x in a))
    lookup = {p: i for i, p in enumerate(leaders)}
    # 极短期限可能让不同计时器相同。按固定枚举顺序取第一组相邻值。
    adjacent = {}
    for a in families:
        for j, x in enumerate(a):
            adjacent.setdefault(
                x, (lookup[a[max(j - 1, 0)]], lookup[a[min(j + 1, len(a) - 1)]])
            )
    near = np.array([adjacent[p] for p in leaders])
    other = [
        orig._replace(breakout=br, life_b=n, trail_b=v, lift=x, wait=y)
        for br, n, v, (x, y) in product(BR, LIFE_B, TRAIL_B, LIFT)
    ]
    return leaders, other, near


@njit(cache=True)
def measure(x, month):
    n = len(x)
    start = prev = 1.0
    a = b = mu = sq = neg = dd = 0.0
    count = wins = 0
    for i in range(n):
        prev = x[i, 0]
        r = x[i, 19]
        mu += r
        sq += r * r
        neg += min(r, 0.0) ** 2
        dd = max(dd, x[i, 2])
        count += int(x[i, 3])
        wins += int(x[i, 4])
        if i + 1 == n or month[i] != month[i + 1]:
            value = log(prev / start)
            if value > a:
                a, b = value, a
            elif value > b:
                b = value
            start = prev
    vol = sqrt(max(0.0, (sq - mu**2 / n) * 242 / max(n - 1, 1)))
    g = log(prev) * 242 / n
    sr = mu * 242 / n / max(vol, 1.0e-12)
    v = assess(
        sr,
        mu * 242 / n,
        sqrt(neg * 242 / n),
        (log(prev) - a - b) * 242 / n,
        vol,
        g,
        dd,
        (wins + 5) / (count + 10),
    )
    return v, prev - 1, dd, sr, float(count), wins / max(count, 1)


@njit(cache=True, parallel=True)
def solo(t, book, lo, mode, lag, event, tr):
    ym = t.day[lo:] // 100
    block = np.empty(0, np.bool_)
    out = np.empty((len(book), 6))
    for j in prange(len(book)):
        x = e.track(
            t,
            book,
            np.array([j], np.int32),
            lo,
            len(t.day),
            mode,
            lag,
            event,
            tr,
            block,
        )
        out[j, :] = measure(x, ym)
    return out


def evaluate(t, lo, tr, window, book):
    m = np.array(book, float)
    z = np.array(
        [
            solo(t, m, lo, *d.scene(mode), event, tr)
            for _, mode, event in grid.scopes(t, lo, tr, window)
        ]
    )
    valid = z[:, :, 4].min(axis=0) * 242 >= (len(t.day) - lo) * 8
    score = z[:, :, 0]
    return (
        0.5 * score.mean(axis=0) + 0.3 * score.min(axis=0) + 0.2 * score[0],
        valid,
        z[0],
    )


def choose(t, lo, tr, window, arm, space):
    leaders, other, near = space
    score, ok, matched = evaluate(t, lo, tr, window, leaders + other)
    n = len(leaders)
    sm = (score[:n] + score[near].sum(axis=1)) / 3
    offer = []
    summary = []

    def save(indices, which):
        ids = indices[ok[indices]]
        if not len(ids):
            return None
        smooth = (
            int(ids[sm[ids].argmax()])
            if which == "leader"
            else int(ids[score[ids].argmax()])
        )
        peak = int(ids[score[ids].argmax()])
        summary.append(
            dict(
                window=window,
                name=d.ARMS[arm],
                branch=which,
                size=len(indices),
                valid=len(ids),
                top=score[peak],
                mean=score[ids].mean(),
                selected=score[smooth],
            )
        )
        return smooth

    best = {}
    for j, off in enumerate(other, n):
        best.setdefault((off.lift, off.wait, off.life_b), []).append(j)
    breaks = {}
    for value, ids in best.items():
        selected = save(np.array(ids), "breakout")
        if selected is not None:
            breaks[value] = other[selected - n]
    groups = {}
    for i, leg in enumerate(leaders):
        groups.setdefault((leg.life, group(leg)), []).append(i)

    def record(r, part, typ, idx):
        offer.append(
            dict(
                window=window,
                source=part,
                selection=typ,
                combo=GROUP[group(r)],
                score=score[idx],
                smoothed=sm[idx] if idx < n else score[idx],
                gain=matched[idx, 1],
                dd=matched[idx, 2],
                sharpe=matched[idx, 3],
                **d.original_fields(r),
            )
        )

    for k, leg in breaks.items():
        record(leg, "breakout", "raw", n + other.index(leg))
    out = []
    base = anchor(arm)
    for value, ids in groups.items():
        ids = np.array(ids)
        first = save(ids, "leader")
        if first is None:
            continue
        others = ids[
            ok[ids]
            & np.array([leaders[i].leader != leaders[first].leader for i in ids])
        ]
        for idx in [first] + (
            [int(others[score[others].argmax()])] if len(others) else []
        ):
            leg = leaders[idx]
            record(leg, "leader", "smooth" if idx == first else "price", idx)
            out.append(leg)
            for term in LIFE_B:
                chosen = breaks.get((leg.lift, leg.wait, term))
                if chosen is not None:
                    out.append(
                        leg._replace(
                            breakout=chosen.breakout,
                            life_b=term,
                            trail_b=chosen.trail_b,
                        )
                    )
    out.extend(base._replace(life=n) for n in LIFE)
    out = list(dict.fromkeys(out))
    assert len(out) and all(d.check(p) for p in out)
    return out, offer, summary

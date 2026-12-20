"""滚动起点、旧仓继承和重启的区别。以此前的信息每季选择一次参数，保留训练截止日。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220 import engine as old
from research.rotation_v4_20261220 import rules as prev
from research.rotation_v4_20261220.inputs import Feed

from . import account as e
from . import catalog, inputs, training
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST


@njit(cache=True, parallel=True)
def reset(t, signals, book, weights, index, ev, lo, width, original):
    days = len(t.day) - lo - width + 1
    out = np.empty((days, e.NSTAT))
    trace = np.empty((0, 0))
    blank = np.empty((0, 0, 0))
    delta = np.empty(0)
    for i in prange(days):
        feed = Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4])
        if original:
            old.trade(
                feed,
                book,
                weights,
                index,
                lo + i,
                lo + i + width,
                0,
                0,
                ev,
                out[i],
                trace,
                blank,
                blank,
                delta,
            )
        else:
            e.trade(
                feed,
                book,
                weights,
                index,
                lo + i,
                lo + i + width,
                0,
                0,
                ev,
                out[i],
                trace,
                blank,
                blank,
                delta,
            )
    return out


def windows(src, k, p, start, out):
    s, y, v, q = c.simulate(src, k, p, start)
    original = k in inputs.OLD
    if original:
        lft, rt, w, idx = prev.book(src.t, p)
        book = np.stack([lft, rt], axis=1)
    else:
        x, idx = r.book(src.t, p)
        book, w = e.split(x)
    lo = src.lo(start)
    for width in [126, 242]:
        z = reset(
            src.t, src.feed[1:], book, w, idx, e.faults(src.t), lo, width, original
        )
        nav = np.r_[1.0, y.nav]
        rows = np.lib.stride_tricks.sliding_window_view(nav, width + 1)
        gain = rows[:, -1] / rows[:, 0] - 1
        dd = 1 - (rows / np.maximum.accumulate(rows, axis=1)).min(axis=1)
        daily = rows[:, 1:] / rows[:, :-1] - 1
        sharpe = daily.mean(1) * np.sqrt(242) / np.maximum(daily.std(1, ddof=1), 1e-9)

        def partial(v):
            values = np.r_[0, v.cumsum()]
            return values[width:] - values[:-width]

        n = partial(y.n)
        win = partial(y.win) / np.maximum(n, 1)
        observed = np.stack([gain, dd, win, n, sharpe], axis=1)
        np.testing.assert_allclose(z[0, :5], observed[0], atol=1.0e-9)
        for i in (0, len(z) // 2, len(z) - 1):
            hi = lo + i + width
            row = c.stats(
                src,
                k,
                p,
                src.days[lo + i],
                end=src.days[hi] if hi < len(src.days) else None,
            )
            np.testing.assert_allclose(z[i, :5], row.iloc[:5], atol=1.0e-9)
        for style, a in (("reset", z[:, :5]), ("carry", observed)):
            out["paths"].append(
                pd.DataFrame(a, columns=e.FIELDS[:5]).assign(
                    tag=k,
                    start=start,
                    days=width,
                    style=style,
                    first=y.index[: len(z)],
                    last=y.index[width - 1 :],
                )
            )


def relative(p):
    out = []
    for (start, days, style), sub in p.groupby(["start", "days", "style"], sort=False):
        z = {
            k: t.sort_values("first").reset_index(drop=True)
            for k, t in sub.groupby("tag", sort=False)
        }
        for k, h in z.items():
            if k in inputs.OLD:
                continue
            for baseline in ["v4", "K15W", "KK4", "J", "L35", "L45_U", "C45"]:
                x = z[baseline]
                assert np.array_equal(x["first"], h["first"])
                out.append(
                    dict(
                        start=start,
                        days=days,
                        style=style,
                        tag=k,
                        baseline=baseline,
                        n=len(h),
                        gain=(h.gain > x.gain + 1.0e-10).mean(),
                        tie=(abs(h.gain - x.gain) <= 1.0e-10).mean(),
                        median=(h.gain - x.gain).median(),
                        low=(h.gain - x.gain).min(),
                        sharpe=(h.sharpe > x.sharpe + 1e-10).mean(),
                        lower=(h.dd < x.dd - 1.0e-10).mean(),
                        positive=(h.gain > 0).mean(),
                        maxdd=h.dd.max(),
                        mindd=h.dd.min(),
                        worst=h.gain.min(),
                    )
                )
    return pd.DataFrame(out)


def run(data):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    models = {**c.base(data), **catalog.read()}
    for b in (FIRST, DIRECT):
        for k, p in models.items():
            windows(src, k, p, b, out)
    result = c.join(out)
    result["relative"] = relative(result["paths"])
    return result


def quarter(data):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    d = src.days
    # 首段沿用截至 2022 年末生成的原计划。每季首个交易日收盘有权采用新参数。
    date = [
        10000 * y + 100 * m + 1
        for y in range(2023, 2027)
        for m in (1, 4, 7, 10)
        if FIRST < 10000 * y + 100 * m + 1 <= inputs.END
    ]
    models = {
        f"Q_{k}": {0: v}
        for k, v in [(a, training.load()["F_" + a]) for a in training.PICKS]
    }
    for cutoff in date:
        day = int(d[src.lo(cutoff)])
        begin = int(d[max(0, src.lo(cutoff) - 3 * 242)])
        x, _ = training.train(src, begin, day, day)
        out["folds"].extend(x)
        for row in x:
            models["Q_" + row["tag"]][day] = r.parse([row[k] for k in r.COLUMNS])
    for k, p in models.items():
        for b in (FIRST, DIRECT):
            for mode in ("matched", "joint_late"):
                stats, g, bank, lots = e.run(src, p, b, mode)
                out["summary"].append(
                    dict(tag=k, start=b, mode=mode, **stats.to_dict())
                )
                for day in p:
                    if day <= b:
                        continue
                    reduced = {d0: v for d0, v in p.items() if d0 < day}
                    until = src.lo(day) + 1
                    _, y, b0, l0 = e.run(src, reduced, b, mode, end=src.days[until])
                    n = until - src.lo(b)
                    np.testing.assert_array_equal(y.nav, g.nav.iloc[:n])
                    np.testing.assert_array_equal(b0[:-1], bank[: n - 1])
                    np.testing.assert_array_equal(l0, lots[:n])
                from research.rotation_v4_20261220.ledger import annual, record

                out["annual"].extend(annual(k, record(g), start=b, mode=mode))
    return c.join(out)

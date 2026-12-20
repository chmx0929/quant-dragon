"""时间错位诊断与共同月份重排。归因试验均不接入盘前模型。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.exposure import scale
from research.board_v4_20261220.accounts import brief, daily
from research.ladder_v4_20261220.inference import monthly

from .accounts import OUTSIDE, PRINCIPAL
from .designs import APE, MAIN, G, R, decode
from .execution import BASES


def intervals(q, n=10000):
    rng = np.random.default_rng(20261220043)
    rows = []
    for start in (G, R, MAIN):
        v = {k: monthly(q, k, start) for k in PRINCIPAL}
        m = len(v["D2"])
        for span in (1, 3, 6):
            at = rng.integers(m, size=(n, (m + span - 1) // span, 1))
            indices = ((at + np.arange(span)) % m).reshape(n, -1)[:, :m]
            count = np.empty((n, m))
            for i in range(m):
                count[:, i] = (indices == i).sum(axis=1)
            assert (count.sum(1) == m).all()
            for tag, ref in product(PRINCIPAL, BASES):
                if tag == ref:
                    continue
                diff = v[tag] - v[ref]
                z = count @ diff
                rows.append(
                    dict(
                        start=start,
                        tag=tag,
                        base=ref,
                        block=span,
                        months=m,
                        draws=n,
                        changed=(np.abs(diff) > 1.0e-10).sum(),
                        relative=np.expm1(diff.sum()),
                        low=np.expm1(np.quantile(z, 0.025)),
                        high=np.expm1(np.quantile(z, 0.975)),
                        nonpositive=(z <= 1.0e-11).mean(),
                        omit_best=np.expm1(diff.sum() - diff.max()),
                        omit_worst=np.expm1(diff.sum() - diff.min()),
                        positive=(diff > 1.0e-10).sum(),
                        negative=(diff < -1.0e-10).sum(),
                    )
                )
    return pd.DataFrame(rows)


def rolling(lab, q):
    """月初重置，取整段连续交易月份。起始月 2023-04 与末月 2026-12 不完整，另报排除两者的分组。"""
    rows = []
    pairs = []
    days = lab.days[lab.days >= G]
    months, idx = np.unique(days // 100, return_index=True)
    starts = days[idx]
    for span in (6, 12, 18, 24):
        for i in range(len(months) - span + 1):
            first = int(starts[i])
            stop = int(starts[i + span]) if i + span < len(months) else None
            for mode in ("matched", "direct"):
                for tag in PRINCIPAL:
                    res = brief(q[tag], first, mode, stop)
                    rows.append(
                        dict(
                            tag=tag,
                            span=span,
                            mode=mode,
                            start=first,
                            stop=stop or 0,
                            full=i > 0 and bool(stop),
                            **res,
                        )
                    )
    d = pd.DataFrame(rows)
    for (span, mode), sub in d.groupby(["span", "mode"]):
        for whole in (False, True):
            f = sub[sub.full] if whole else sub
            tmp = {
                k: g.sort_values("start").set_index("start")
                for k, g in f.groupby("tag")
            }
            for tag, ref in product(PRINCIPAL, BASES):
                if tag == ref:
                    continue
                a, b = tmp[tag], tmp[ref]
                rel = (1 + a.gain) / (1 + b.gain) - 1
                better = rel > 1.0e-10
                lower = a.dd < b.dd - 1.0e-10
                win = a.win >= b.win - 1.0e-10
                pairs.append(
                    dict(
                        tag=tag,
                        base=ref,
                        mode=mode,
                        span=span,
                        full_only=whole,
                        n=len(a),
                        better=better.sum(),
                        safer=lower.sum(),
                        both=(better & lower).sum(),
                        all3=(better & lower & win).sum(),
                        median=rel.median(),
                        low=rel.min(),
                        high=rel.max(),
                        worst=rel.idxmin(),
                        min_gain=a.gain.min(),
                        worst_dd=a.dd.max(),
                        min_n=a.n.min(),
                        loss=(a.gain < 0).sum(),
                        unsettled=a.held.sum(),
                    )
                )
    return dict(rolling=d, roll_pairs=pd.DataFrame(pairs))


def marked(f, multipliers):
    """交易在真实发生的路径上改变预算，逐日更新净值峰值与最大回撤，个股回报保持。"""
    nav = f.nav.to_numpy()
    origin = np.flatnonzero(f.bought.to_numpy())
    closed = np.flatnonzero(f.sold.to_numpy())
    assert len(origin) == len(closed) == multipliers.shape[1]
    size = len(multipliers)
    capital = np.ones(size)
    best = capital.copy()
    worst = capital.copy()
    for i, (buy, sell) in enumerate(zip(origin, closed, strict=True)):
        change = nav[buy : sell + 1] / nav[buy - 1] - 1.0
        for r in change:
            now = capital * (1.0 + multipliers[:, i] * r)
            np.maximum(best, now, out=best)
            np.minimum(worst, now / best, out=worst)
        capital = now
    return capital - 1, 1 - worst


def shuffle(lab, q, index, n=10000):
    rng = np.random.default_rng(20261220045)
    rows = []
    for start, k in product(
        (G, R, MAIN),
        (
            "D2",
            "A",
            "APE",
            "Best",
            "Stable",
            "Balance",
            "Lean",
            "Guard",
            "Safety",
            "AllWeather",
            "W",
            *OUTSIDE,
        ),
    ):
        f = daily(q[k], start)
        src = lab.days.searchsorted(start) + np.flatnonzero(f.bought) - 1
        r = APE if k == "W" else decode(index[k[2:] if k in OUTSIDE else k])
        nominal = lab.budget(r[7:], keep=1.0)[src]
        action = (
            np.ones(len(src))
            if k == "W" or k in OUTSIDE
            else np.where(lab.mask[src], 0.5, 1.0)
        )
        actual = q[k][1][2][src]
        np.testing.assert_array_equal(actual, scale(nominal * action))
        group = (lab.days[src] // 10000) * 10 + (lab.a.p[src, 0] < 0)
        randomized = np.broadcast_to(nominal, (n + 1, len(src))).copy()
        move = 0
        for g in np.unique(group):
            pos = np.flatnonzero(group == g)
            if np.ptp(nominal[pos]) > 1.0e-10:
                move += len(pos)
            randomized[1:, pos] = rng.permuted(randomized[1:, pos], axis=1)
        factors = scale(randomized * action) / actual
        gain, dd = marked(f, np.asfortranarray(factors))
        np.testing.assert_allclose(
            [gain[0], dd[0]], [f.nav.iat[-1] - 1.0, f.drawdown.max()], atol=1e-10
        )
        rows.append(
            dict(
                tag=k,
                start=start,
                n=len(src),
                moves=move,
                groups=len(np.unique(group)),
                draws=n,
                cap=(nominal >= 1.25 - 1e-11).sum(),
                gain=gain[0],
                dd=dd[0],
                median=np.median(gain[1:]),
                low=np.quantile(gain[1:], 0.025),
                high=np.quantile(gain[1:], 0.975),
                med_dd=np.median(dd[1:]),
                at_least=(gain[1:] >= gain[0] - 1.0e-10).mean(),
                same_or_lower_dd=(dd[1:] <= dd[0] + 1.0e-10).mean(),
                both=(
                    (gain[1:] >= gain[0] - 1.0e-10) & (dd[1:] <= dd[0] + 1.0e-10)
                ).mean(),
            )
        )
    return pd.DataFrame(rows)


def run(lab, q, index):
    return dict(
        **rolling(lab, q), intervals=intervals(q), shuffle=shuffle(lab, q, index)
    )

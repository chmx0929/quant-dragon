"""事后对照。平移和乱序的标签只用于安慰剂，不能进入任何真实发单路径。"""

from __future__ import annotations

from copy import copy
from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.resilience import quick

from .accounts import MAIN, H, L, X, Y, brief, daily
from .prices import high

SEED = 20261220
KEYS = ["n", "win", "gain", "dd", "score"]


def outcomes(base, start, stamps, masks, mode="matched"):
    """把市场标签压缩到会改变发单决定的信号日。只折叠完全相同的路径，按原频率还原。"""
    b, r, _ = base[1]
    sim = copy(b)
    sim.p = b.p.copy()
    uniq, where = np.unique(np.packbits(masks, axis=1), axis=0, return_inverse=True)
    states = np.unpackbits(uniq, axis=1, count=len(stamps)).astype(bool)
    out = []
    for ix in states:
        sim.p[stamps, 0] = np.where(ix, 0, b.p[stamps, 0])
        vals = quick(sim.run(start, r, mode))
        out.append([vals[k] for k in KEYS])
    return np.array(out)[where.ravel()], len(states)


def rotate(signal, days, years, stamps, offsets):
    ret = np.zeros((len(offsets), len(stamps)), bool)
    for k, year in enumerate(years):
        ix = np.flatnonzero(days // 10000 == year)
        groups = days[stamps] // 10000 == year
        place = stamps[groups] - ix[0]
        assert (np.diff(ix) == 1).all() and offsets[:, k].max() < len(ix)
        ret[:, groups] = signal[ix[(place[None, :] - offsets[:, k, None]) % len(ix)]]
    return ret


def percentiles(tag, real, vals, distinct, extra=None):
    n, w, g, d, s = vals.T
    assert np.isfinite(vals).all()
    better = g >= real["gain"] - 1e-11
    draw = d <= real["dd"] + 1e-11
    wins = w >= real["win"] - 1e-11
    row = dict(
        test=tag,
        cases=len(n),
        paths=distinct,
        observed_n=real["n"],
        observed_win=real["win"],
        observed_gain=real["gain"],
        observed_dd=real["dd"],
        observed_score=real["score"],
        gain_tail=better.mean(),
        dd_tail=draw.mean(),
        win_tail=wins.mean(),
        all_three=(better & draw & wins).mean(),
        score_tail=(s >= real["score"] - 1e-11).mean(),
        **(extra or {}),
    )
    for j, x in enumerate([n, w, g, d, s]):
        for p in [5, 50, 95]:
            row[f"{KEYS[j]}_{p}"] = np.percentile(x, p)
    return row


def placebo(a, q, z):
    rng = np.random.default_rng(SEED)
    rows = []
    days = a.days
    young = z.distinct.to_numpy()
    stamp = np.flatnonzero((a.p[:, 0] != 0) & (days >= MAIN) & (days < 20230101))
    years = np.array([2020, 2021, 2022])
    sizes = np.array([(days // 10000 == y).sum() for y in years])
    # 2022 的差异日没有首名。两年精确平移固定另外所有日期不变。
    both = np.indices(tuple(sizes[:2])).reshape(2, -1).T
    shift = rotate(young, days, years[:2], stamp, both)
    shift[:, days[stamp] // 10000 == 2022] = young[stamp[days[stamp] // 10000 == 2022]]
    assert np.array_equal(shift[0], young[stamp])
    for mode in ("matched", "direct"):
        vals, m = outcomes(q[Y], MAIN, stamp, shift, mode)
        true = brief(q[X], MAIN, mode)
        np.testing.assert_allclose([true[k] for k in KEYS], vals[0], atol=1e-11)
        rows.append(percentiles("shift_2020_2021_" + mode, true, vals, m))
        exact = vals[:, 0] == true["n"]
        rows.append(percentiles("same_count_" + mode, true, vals[exact], np.nan))
    all_year = rotate(
        young, days, years, stamp, rng.integers(sizes, size=(20000, len(sizes)))
    )
    # 固定每年、每个分支出现的首名个数，打乱高板落在哪些信号。允许持仓重叠和未成交。
    shuffle = np.zeros_like(all_year)
    for year, lead in product(years, [True, False]):
        group = (days[stamp] // 10000 == year) & ((a.p[stamp, 0] > 0) == lead)
        if group.any():
            v = young[stamp[group]]
            shuffle[:, group] = rng.permuted(
                np.broadcast_to(v, (len(shuffle), len(v))), axis=1
            )
            assert (shuffle[:, group].sum(axis=1) == v.sum()).all()
    for tag, mask in [("three_year_shift", all_year), ("year_branch", shuffle)]:
        vals, m = outcomes(q[Y], MAIN, stamp, mask)
        rows.append(percentiles(tag, brief(q[X]), vals, m))
    # 只校正此处的 20 条高板规则，完整保留每年波段与规则之间的相关性。未校正上轮所有搜索。
    active = np.flatnonzero((a.p[:, 0] != 0) & (days >= MAIN))
    yrs = np.unique(days[days >= MAIN] // 10000)
    shifts = rng.integers(
        [(days // 10000 == yr).sum() for yr in yrs], size=(4096, len(yrs))
    )
    centers = []
    masks = []
    for span, level in product((3, 5, 7, 10), range(10, 15)):
        v = high(z.board, span, level).to_numpy()
        masks.append(rotate(v, days, yrs, active, shifts))
        centers.append(v[active])
    actual, _ = outcomes(q[L], MAIN, active, np.stack(centers))
    best = actual[:, 4].argmax()
    random_paths, m = outcomes(q[L], MAIN, active, np.concatenate(masks))
    arr = random_paths.reshape(len(masks), len(shifts), -1)
    best_by_score = arr[arr[:, :, 4].argmax(axis=0), np.arange(len(shifts))]
    true = brief(q[X])
    top = dict(zip(KEYS, actual[best]))
    rows.append(percentiles("same_shift_5_12", true, arr[7], np.nan))
    assert np.array_equal(centers[7], z.all_hi.to_numpy()[active])
    for benchmark, rec in [("vs_x", true), ("vs_best", top)]:
        rows.append(
            percentiles(
                "best_of_20_" + benchmark,
                rec,
                best_by_score,
                m,
                dict(
                    maximum_gain_tail=(
                        arr[:, :, 2].max(axis=0) >= rec["gain"] - 1e-11
                    ).mean()
                ),
            )
        )
    return pd.DataFrame(rows)


def intervals(q):
    """月度整块重抽样。固定账户路径，比较每对策略相同月份的净值比变化，不重新模拟策略。"""
    rows = []
    for base, test in [
        (Y, X),
        (L, X),
        (H, X),
        ("v4", X),
        ("v4", H),
        ("v4", "h_original"),
        (H, "h_original"),
    ]:
        for s in (MAIN, 20220101, 20250116):
            ref = daily(q[base], s).nav
            new = daily(q[test], s).nav
            v = np.log(new / ref)
            m = v.diff().fillna(v.iloc[0]).groupby(ref.index // 100).sum().to_numpy()
            for length in (1, 3, 6, 12):
                rng = np.random.default_rng(SEED + length)
                j = rng.integers(len(m), size=(10000, int(np.ceil(len(m) / length))))
                idx = ((j[:, :, None] + np.arange(length)) % len(m)).reshape(
                    len(j), -1
                )[:, : len(m)]
                totals = m[idx].sum(axis=1)
                lo, hi = np.expm1(np.quantile(totals, [0.025, 0.975]))
                rows.append(
                    dict(
                        base=base,
                        test=test,
                        start=s,
                        months=len(m),
                        block=length,
                        changed_months=np.sum(abs(m) > 1e-10),
                        relative=np.expm1(m.sum()),
                        low=lo,
                        high=hi,
                        nonpositive=(totals <= 1e-10).mean(),
                    )
                )
    return pd.DataFrame(rows)

"""配对日历月份比较、重复选参极值、按年及分支随机化；仅作事后诊断。"""

from itertools import product
import numpy as np
import pandas as pd
from .signals import V, H, S, B, G, MAIN, R
from .grid import batch
from .focus import TARGETS, series
from research.board_v4_20261220.accounts import daily
from research.auction_v4_20261219.single import R25

TESTS = (
    "A",
    "C",
    "K",
    "Q",
    "D",
    "P",
    "W",
    "W_fixed",
    "W_soft",
    "split_price",
    "ridge_history",
    "ridge_two",
)
SEED = 261220


def monthly(q, tag, s):
    f = daily(q[tag], s)
    delta = np.diff(np.log(np.r_[1.0, f.nav.to_numpy()]))
    return np.bincount(np.unique(f.index // 100, return_inverse=True)[1], weights=delta)


def matrix(q, s):
    return {name: monthly(q, name, s) for name in (*TESTS, V, H, S, B)}


def sampling(q):
    rng = np.random.default_rng(SEED)
    rows = []
    for s in (MAIN, G, R):
        x = matrix(q, s)
        n = len(x[S])
        for span in (1, 3, 6):
            at = rng.integers(n, size=(10000, (n + span - 1) // span, 1))
            indexes = ((at + np.arange(span)) % n).reshape(len(at), -1)[:, :n]
            for tag, ref in product(TESTS, (V, H, S, B, "C")):
                if tag == ref:
                    continue
                diff = x[tag] - x[ref]
                z = diff[indexes].sum(axis=1)
                rows.append(
                    dict(
                        start=s,
                        tag=tag,
                        base=ref,
                        block=span,
                        months=n,
                        changed_months=int((abs(diff) > 1e-10).sum()),
                        relative=np.expm1(diff.sum()),
                        low=np.expm1(np.quantile(z, 0.025)),
                        high=np.expm1(np.quantile(z, 0.975)),
                        nonpositive=np.mean(z <= 1.0e-11),
                        omit_best=np.expm1(diff.sum() - diff.max()),
                        omit_worst=np.expm1(diff.sum() - diff.min()),
                    )
                )
    return pd.DataFrame(rows)


def multiplicity(q, arrays, additional):
    """共同符号只作用于固定历史净值之差。块太少时穷举全部符号。"""
    x = matrix(q, G)
    extra = [t for t in q if t != S]
    base = x[S]
    names = [*TESTS, V, H, B]
    mats = [*arrays, additional, np.array([monthly(q, k, G) for k in extra])]
    scopes = ["risk", "quotes", "signals_hold", "controls", "other"]
    for m in mats:
        assert m.shape[1] == len(base) and np.isfinite(m).all()
    bench = np.stack([x[k] - base for k in names])
    count = sum(len(a) for a in mats)
    rows = []
    rounded = np.ascontiguousarray(np.round(np.vstack(mats), 9))
    rounded[rounded == 0] = 0.0
    distinct = len(
        np.unique(rounded.view(np.dtype((np.void, rounded.dtype.itemsize * len(base)))))
    )
    del rounded
    for span in (1, 3, 6):
        splits = np.arange(0, len(base), span)
        n = len(splits)
        exact = n <= 12
        if exact:
            flip = np.array(list(product((-1.0, 1.0), repeat=n)), float).T
        else:
            flip = np.random.default_rng(SEED + span).choice(
                [1.0, -1.0], size=(n, 4096)
            )
        draws = flip.shape[1]

        def convert(path):
            z = path.copy()
            z[np.abs(z) < 1e-11] = 0.0
            v = np.add.reduceat(z, splits, axis=1)
            r = np.sqrt((v * v).sum(axis=1))
            return v / np.maximum(1.0e-13, r)[:, None]

        pts = convert(bench)
        random = pts @ flip
        actual = pts.sum(axis=1)
        maxima = {}
        for group, mat in zip(scopes, mats, strict=True):
            win = np.full(draws, -np.inf)
            for i in range(0, len(mat), 2048):
                values = convert(mat[i : i + 2048] - base)
                block = values @ flip
                win = np.maximum(win, block.max(axis=0))
            maxima[group] = win
        allmax = np.maximum.reduce(list(maxima.values()))
        for j, tag in enumerate(names):

            def p(win):
                return (int(not exact) + sum(win >= actual[j] - 1.0e-9)) / (
                    draws + int(not exact)
                )

            rows.append(
                dict(
                    start=G,
                    tag=tag,
                    base=S,
                    cases=count,
                    grid=sum(len(a) for a in arrays),
                    supplement=len(additional),
                    unique9=distinct,
                    span=span,
                    blocks=n,
                    draws=draws,
                    exhaustive=exact,
                    observed=actual[j],
                    single=p(random[j]),
                    risk_group=p(maxima["risk"]),
                    prices=p(maxima["quotes"]),
                    expanded=p(maxima["signals_hold"]),
                    max_adjusted=p(allmax),
                )
            )
    return pd.DataFrame(rows)


def placebo(u, q, n=4096):
    """对相同日历年度平移或把标记重分给同年同分支机会。总开关频率不参与实时交易。"""
    a = u.a
    days = a.days
    original = u.books["strength"].p
    plan = q["C"][1][0].p
    rows = []
    for s in (G, MAIN):
        lo = days.searchsorted(s)
        for label, kind in product(("K", "Q", "D"), ("year", "branch")):
            flag = series(u, label)
            switch = np.zeros((n, len(days)), bool)
            rng = np.random.default_rng(SEED + s)
            for yr in np.unique(days[lo:] // 10000):
                idx = np.flatnonzero((days // 10000 == yr) & (days >= s))
                if kind == "year":
                    at = (
                        rng.integers(len(idx), size=(n, 1)) + np.arange(len(idx))
                    ) % len(idx)
                    switch[:, idx] = flag[idx[at]]
                else:
                    for side in (1, -1):
                        live = idx[original[idx, 0] * side > 0]
                        moves = int(flag[live].sum())
                        if moves > 0:
                            r = np.argsort(rng.random((n, len(live))), axis=1)[
                                :, :moves
                            ]
                            switch[np.arange(n)[:, None], live[r]] = True
            switch[0] = flag
            rt = TARGETS[label][2]
            configs = np.column_stack(
                [np.zeros(n), np.arange(n), np.full(n, rt), np.zeros((n, 4))]
            ).astype(np.int32)
            z, _ = batch(
                days,
                a.x.bars,
                np.array([plan]),
                a.cool,
                a.calm,
                configs,
                switch,
                lo,
                len(days),
                0,
                np.array([R25], float),
                np.array([], int),
            )
            for trial in (0, 1, n // 2):
                item = u.make("strength", keep=rt, custom=switch[trial])
                f = daily(item, s)
                np.testing.assert_allclose(
                    [f.nav.iloc[-1] - 1, f.drawdown.max(), f.win.sum(), f.sold.sum()],
                    z[trial, [3, 4, 0, 1]],
                    atol=1e-10,
                )
            control = daily(q[label], s)
            np.testing.assert_allclose(z[0, 3], control.nav.iloc[-1] - 1, atol=1e-10)
            win, gain, dd, score = z[1:, 2:6].T
            more = gain + 1e-10 >= z[0, 3]
            rows.append(
                dict(
                    tag=label,
                    kind=kind,
                    start=s,
                    draws=n - 1,
                    original=z[0, 3],
                    gain_median=np.median(gain),
                    gain_tail=more.mean(),
                    score_tail=(score + 1e-10 >= z[0, 5]).mean(),
                    joint=(
                        more & (win + 1e-10 >= z[0, 2]) & (dd <= z[0, 4] + 1e-10)
                    ).mean(),
                    q05=np.quantile(gain, 0.05),
                    q95=np.quantile(gain, 0.95),
                )
            )
    return pd.DataFrame(rows)


def run(u, q, mats, additional):
    return dict(
        intervals=sampling(q),
        placebo=placebo(u, q),
        maximum=multiplicity(q, mats, additional),
    )

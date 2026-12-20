"""用同一门槛重查八组网格。触发年龄按原始份额，贡献按同股同日账户的每日实际对数增长。"""

from __future__ import annotations

from collections import defaultdict
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from . import compact as co
from . import design as d
from . import engine as e
from . import family, fast, spread, suite
from . import portfolios as pf

PIN = "39401ad48c2e1cefee3d61d0dcddf21634bd30a7aac9459d5072969fed092306"
COLUMNS = (*fast.COLUMNS, "top3", "max_day", "day6", "day2", "max_age", "hh", "top1")


@njit(cache=True, parallel=True)
def preprocess(t, book, lo, tr):
    data = fast.records(t, book, lo, 0, 0, np.zeros((len(t.day), 4), np.int32), tr)
    n = len(t.day) - lo
    value = np.zeros((len(book), n, 13))
    for j in prange(len(book)):
        x = e.track(
            t,
            book,
            np.array([j], np.int32),
            lo,
            len(t.day),
            0,
            0,
            np.zeros((len(t.day), 4), np.int32),
            tr,
            np.empty(0, np.bool_),
        )
        ages = np.zeros(3, np.int32)
        first = 0
        for i in range(n):
            for k in range(7):
                value[j, i, k] = data[j, i, k]
            if not x[i, 24]:
                continue
            if x[i, 7]:
                first = i
                ages[:] = 0
            for k in range(3):
                if x[i, 28 + k]:
                    ages[k] = i - first + 1
            if x[i, 3] and t.leg[int(x[i, 24]) - 1] == 0:
                for k in range(3):
                    ratio = (
                        book[j, 13 + 4 * k]
                        if k < 2
                        else 100.0 - book[j, 13] - book[j, 17]
                    )
                    value[j, first, 7 + k] = ratio * x[first, 10] * 0.01
                    value[j, first, 10 + k] = ages[k]
    return value


@njit(cache=True)
def put(best, v):
    if v > best[0]:
        best[2] = best[1]
        best[1] = best[0]
        best[0] = v
    elif v > best[1]:
        best[2] = best[1]
        best[1] = v
    elif v > best[2]:
        best[2] = v


@njit(cache=True)
def count_age(counts, x, s):
    for j in range(3):
        if x[7 + j]:
            counts[int(x[10 + j])] += x[7 + j] * s


@njit(cache=True)
def attribute(x, y, w, r):
    before = left = right = 1.0
    opened = False
    prior_a = prior_b = 1.0
    ages = np.zeros(17)
    best = np.zeros(3)
    duplicate = paid = 0
    u = v = bank = 0.0
    for i in range(len(x)):
        if not opened:
            if not (x[i, 1] or y[i, 1]):
                prior_a = x[i, 0]
                prior_b = y[i, 0]
                continue
            left = before * w[i] / prior_a
            right = before * (1.0 - w[i]) / prior_b
        opened = bool(x[i, 1] or y[i, 1])
        if x[i, 3] and y[i, 3]:
            duplicate = int(x[i, 1])
            paid = 0
            bank = 0.0
        if x[i, 3]:
            count_age(ages, x[i], left / before)
        if y[i, 3]:
            count_age(ages, y[i], right / before)
        a = x[i, 0]
        b = y[i, 0]
        value = left * a + right * b
        diff = value - before
        ratio = (
            np.log(value / before) / diff
            if abs(diff) > 1.0e-14 * before
            else 1.0 / before
        )
        u += ratio * left * (a - prior_a)
        v += ratio * right * (b - prior_b)
        if x[i, 4]:
            if int(x[i, 4]) == duplicate:
                paid += 1
                bank += u
            else:
                put(best, u)
            u = 0.0
        if y[i, 4]:
            if int(y[i, 4]) == duplicate:
                paid += 1
                bank += v
            else:
                put(best, v)
            v = 0.0
        if paid == 2:
            put(best, bank)
            duplicate = paid = 0
        before = value
        prior_a = a
        prior_b = b
    growth = np.log(before)
    r[6] = best.sum() / growth if growth > 1.0e-10 else 1.0
    den = ages.sum()
    if den > 0:
        r[7] = ages.max() / den
        r[8] = ages[6] / den
        r[9] = ages[2] / den
        r[10] = ages.argmax()
        r[11] = (ages**2).sum() / (den**2)
    else:
        r[7] = r[8] = r[9] = r[11] = 1.0
        r[10] = 0
    r[12] = best[0] / growth if growth > 1.0e-10 else 1.0
    return abs(r[1] - (before - 1.0))


@njit(cache=True, parallel=True)
def blocks(data, keys, months, w, n):
    values = np.empty((len(keys), w.shape[1], len(COLUMNS)))
    wrong = np.zeros(len(keys))
    for j in prange(len(keys)):
        a, b = keys[j]
        x = data[a]
        y = data[b]
        fast.score(x, y, months, w, n, values[j])
        for k in range(w.shape[1]):
            wrong[j] = max(wrong[j], attribute(x, y, w[:, k], values[j, k]))
    return values, wrong.max()


def panel(t, book, lo, weights, tr):
    raw = preprocess(t, book, lo, tr)
    conflict = raw[:, 1:, 3].any(axis=0) & raw[:, :-1, 2].any(axis=0)
    assert not conflict.any()
    active = raw[:, :, 1].any(axis=0) | raw[:, :, 4].any(axis=0)
    pos = lo + np.flatnonzero(active)
    # 首个交易日日终才可能计划开仓。日历、复核和年化分母都以交易所完整日期为准。
    assert not active[0] and raw[:, :, 10:].max() < 17
    amounts = raw[:, :, 7:10]
    assert np.all((amounts == 0) | (raw[:, :, 10:] > 0))
    value = np.ascontiguousarray(raw[:, active, :])
    weight = fast.factors(t, weights)[pos - 1]
    return value, t.day[pos] // 100, weight


def policy(name, key, lft, rgt, weights, i, j, k):
    p = d.Pair(lft[i], rgt[j], *weights[k])
    if name == "balance" and key.startswith("GK"):
        p = d.Pair(p.right, p.left, 100 - p.middle, -p.shift, p.span)
    return p


def eligible(lft, rgt, weights, ix, values, n):
    scheduled = np.array([6 in d.scheduled(p) for p in [*lft, *rgt]], int)
    term = np.array([p.life for p in [*lft, *rgt]], int)
    valid = np.array([min(w[0], 100 - w[0]) - abs(w[1]) >= 25 for w in weights])

    def shape(x):
        return x[:, None]

    number = shape(scheduled[ix].sum(axis=1))
    cut = (
        shape(term[ix[:, 0]] != term[ix[:, 1]])
        & valid[None, :]
        & (values[:, :, 4] * 242 >= 8 * n)
    )
    lim = (
        (values[:, :, 6] <= 0.30 + 1.0e-10)
        & (values[:, :, 7] <= 0.40 + 1.0e-10)
        & (values[:, :, 8] <= 0.25 + 1.0e-10)
    )
    larger = (
        (values[:, :, 6] <= 0.35 + 1.0e-10)
        & (values[:, :, 7] <= 0.50 + 1.0e-10)
        & (values[:, :, 8] <= 0.35 + 1.0e-10)
    )
    return dict(
        full=np.ones_like(cut),
        different=cut,
        one=cut & (number == 1),
        off=cut & (number == 0),
        spread=cut & lim,
        free=cut & lim & (number == 0),
        loose=cut & larger,
        away=cut & larger & (number == 0),
    )


def best(mask, v):
    for label, col, ceiling in (
        ("gain", 1, 1),
        ("sharpe", 3, 1),
        ("score", 0, 1),
        ("dd4", 1, 0.04),
        ("dd5", 1, 0.05),
    ):
        valid = mask if ceiling == 1 else mask & (v[:, :, 2] <= ceiling + 1.0e-10)
        values = np.where(valid, v[:, :, col], -np.inf)
        a, b = np.unravel_index(values.argmax(), values.shape)
        if valid[a, b]:
            yield label, float(values[a, b]), a, b


def encode(plan):
    return dict(
        middle=plan.middle,
        shift=plan.shift,
        span=plan.span,
        **{
            s + k: v
            for arm, s in ((plan.left, "a_"), (plan.right, "b_"))
            for k, v in arm._asdict().items()
        },
    )


def restore(row):
    def read(side):
        return d.Leg(
            **{
                k: float(row[side + k])
                if k in ("stop", "take", "lock", "pull", "win1", "loss1", "win2")
                else int(row[side + k])
                for k in d.Leg._fields
            }
        )

    return d.Pair(
        read("a_"), read("b_"), int(row["middle"]), int(row["shift"]), int(row["span"])
    )


def core(t, lo, tr, plan):
    g, _, x, y = e.view(t, plan, tr=tr)
    w = g.target.to_numpy()
    values = co.measure(x, y, w, t.day[lo:])[0]
    stat = spread.amounts(t, lo, tr, co.packs(t, [plan]))
    return np.r_[
        values[[0, 1, 2, 5, 4, 3, 10]],
        stat["maximum"][0],
        stat["day6"][0],
        stat["day2"][0],
        stat["most"][0],
        1.0 / stat["diverse"][0],
        values[9],
    ]


def run(env):
    d.verify("FRONTIER_PLAN.md", PIN)
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    tr = env.tr
    n = len(t.day) - lo
    before = monotonic()
    prior = pf.overview()
    all_peaks = []
    counts = []
    checks = []
    observed = defaultdict(int)
    rng = np.random.default_rng(213370006)
    volume = suite.table("summary", "family").set_index(["grid", "case"])
    for name, key, lft, rgt, weights, specific in family.grids():
        data, months, w = panel(t, np.array(lft + rgt, float), lo, weights, tr)
        a = np.arange(len(lft))
        b = np.arange(len(rgt)) + len(lft)
        ix = (
            np.column_stack((a, b))
            if specific
            else np.column_stack((np.repeat(a, len(b)), np.tile(b, len(a))))
        )
        size = len(weights) * len(ix)
        assert not specific or size == specific, (name, key, size, specific)
        observed[name] += size
        winners = {}
        totals = defaultdict(int)
        same = defaultdict(int)
        error = 0.0
        span = 8192
        fkey = key[:2]
        for i in range(0, len(ix), span):
            sub = ix[i : i + span]
            v, mismatch = blocks(data, sub, months, w, n)
            error = max(error, mismatch)
            assert error < 1.0e-8 and np.isfinite(v).all()
            masks = eligible(lft, rgt, weights, sub, v, n)
            refs = {}
            for tag in ("v4", "Four_H_Kpair", "Four_H_G50"):
                z = prior.loc[tag]
                refs[tag] = (
                    (v[:, :, 1] >= z.gain - 1.0e-9)
                    & (v[:, :, 2] <= z.dd + 1.0e-9)
                    & (v[:, :, 3] >= z.sharpe - 1.0e-9)
                    & (v[:, :, 5] >= z.win - 1.0e-9)
                )
            for k, ok in masks.items():
                totals[k] += int(ok.sum())
                for tag, c in refs.items():
                    same[k, tag] += int((ok & c).sum())
                if not ok.any():
                    continue
                for label, metric, j, h in best(ok, v):
                    if (k, label) not in winners or metric > winners[k, label][
                        "criterion"
                    ] + 1.0e-12:
                        first, second = int(sub[j, 0]), int(sub[j, 1] - len(lft))
                        p = policy(name, key, lft, rgt, weights, first, second, h)
                        winners[k, label] = dict(
                            grid=name,
                            case=key,
                            family=fkey,
                            rule=k,
                            target=label,
                            criterion=metric,
                            idx_l=first,
                            idx_r=second,
                            weight=h,
                            **dict(zip(COLUMNS, v[j, h], strict=True)),
                            **encode(p),
                        )
            if i == 0 or i + span >= len(ix):
                for j, h in (
                    (0, 0),
                    (len(sub) - 1, len(w[0]) - 1),
                    (rng.integers(len(sub)), rng.integers(len(w[0]))),
                ):
                    p = policy(
                        name, key, lft, rgt, weights, sub[j, 0], sub[j, 1] - len(lft), h
                    )
                    q = core(t, lo, tr, p)
                    primary = np.r_[0:10, 11:13]
                    diff = np.abs(q[primary] - v[j, h, primary]).max()
                    assert diff < 1.0e-8, (name, key, q, v[j, h])
                    checks.append(
                        dict(grid=name, case=key, idx=i + j, weight=h, err=diff)
                    )
        for k, num in totals.items():
            counts.append(
                dict(
                    grid=name,
                    case=key,
                    family=fkey,
                    rule=k,
                    volume=num,
                    err=error,
                    **{tag: same[k, tag] for tag in refs},
                )
            )
        z = volume.loc[(name, key)]
        np.testing.assert_allclose(
            [np.expm1(z.max_log), z.max_sr],
            [winners["full", "gain"]["gain"], winners["full", "sharpe"]["sharpe"]],
            atol=1.0e-8,
        )
        all_peaks.extend(winners.values())
        print(
            "全量年龄和贡献",
            name,
            key,
            size,
            totals["free"],
            round(monotonic() - before, 1),
            flush=True,
        )
    assert observed == family.COUNT
    table = pd.DataFrame(all_peaks)
    selected = (
        table.sort_values("criterion", ascending=False, kind="stable")
        .drop_duplicates(["family", "rule", "target"])
        .sort_values(["family", "rule", "target"])
    )
    for _, x in selected.iterrows():
        policy_row = restore(x)
        q = core(t, lo, tr, policy_row)
        same = x[list(COLUMNS)].to_numpy(float)
        np.testing.assert_allclose(q[primary], same[primary], atol=1.0e-9)
    count = pd.DataFrame(counts)
    totals = (
        count.groupby(["family", "rule"])[
            ["volume", "v4", "Four_H_Kpair", "Four_H_G50"]
        ]
        .sum()
        .reset_index()
    )
    return dict(
        choices=selected,
        checks=pd.DataFrame(checks),
        grid_max=table,
        counts=count,
        totals=totals,
    ), {"grid_max"}

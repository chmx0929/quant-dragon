"""将两侧路径按日合账，流式计算八组网格在全部 32768 种共同季度符号下的最大值。"""

from __future__ import annotations

from collections import defaultdict
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.d2w_v4_20261220 import multiple as exact
from research.duo_v4_20261220 import multiple as earlier

from . import (
    balance,
    bridge,
    fast,
    offers,
    simple,
    spread,
    suite,
)
from . import (
    design as d,
)
from . import (
    engine as e,
)
from . import (
    portfolios as pf,
)

PIN = "556a66b7655dded90101fbc0488318007b1784afc71f1adfcba4bb27a8772845"
COUNT = {
    "grid": 13413600,
    "expand": 17059390,
    "clocks": 13401165,
    "sprint": 15367680,
    "simple": 4374,
    "bridge": 864,
    "spread": 15840,
    "balance": 221184,
}
RISK = ("log", "sr")
BASES = ("v4", "Four_H_Kpair", "Four_H_G50")


def contributions(day, nav):
    # 年化夏普分子按季度相加，刻度是原路径波动。翻号不重估分母，绝不用于交易。
    nav = np.atleast_2d(nav)
    r = nav / np.concatenate([np.ones((len(nav), 1)), nav[:, :-1]], axis=1) - 1
    scaled = np.sqrt(242.0) / len(day) / np.maximum(1.0e-12, r.std(axis=1, ddof=1))
    q = earlier.quarter(day)
    sr = np.column_stack([r[:, q == i].sum(axis=1) * scaled for i in np.unique(q)])
    return np.stack([earlier.collect(day, nav), sr])


@njit(cache=True)
def trajectory(x, y, quarter, weights, days, dst):
    count = weights.shape[1]
    cash = np.ones(count)
    nav = np.ones(count)
    sq = np.zeros(count)
    total = np.zeros(count)
    frame = 0
    left = right = 1.0
    filled = False
    for i in range(len(quarter)):
        if not filled:
            if not (x[i, 1] or y[i, 1]):
                continue
            frame = i
            left = x[i - 1, 0] if i else 1.0
            right = y[i - 1, 0] if i else 1.0
            for k in range(count):
                cash[k] = nav[k]
        filled = bool(x[i, 1] or y[i, 1])
        a = x[i, 0] / left
        b = y[i, 0] / right
        q = quarter[i]
        for k in range(count):
            w = weights[frame, k]
            val = cash[k] * (w * a + (1.0 - w) * b)
            factor = val / nav[k]
            nav[k] = val
            diff = factor - 1.0
            dst[0, k, q] += np.log(factor)
            dst[1, k, q] += diff
            sq[k] += diff * diff
            total[k] += diff
    for k in range(count):
        sd = np.sqrt(max(0.0, (sq[k] - total[k] ** 2 / days) / (days - 1)))
        factor = np.sqrt(242.0) / days / max(1.0e-12, sd)
        for j in range(15):
            dst[1, k, j] *= factor


@njit(cache=True, parallel=True)
def batch(raw, keys, quarter, weights, n):
    size = weights.shape[1]
    out = np.zeros((2, len(keys) * size, 15))
    for i in prange(len(keys)):
        a, b = keys[i]
        trajectory(
            raw[a], raw[b], quarter, weights, n, out[:, i * size : (i + 1) * size]
        )
    return out


def arms(name):
    if name == "grid":
        a = d.design()[1]
        return {(i, 0): [p for p in a if p.arm == i] for i in range(3)}
    g = suite.table(
        {"expand": "offers", "clocks": "options", "sprint": "bank"}[name], name
    )
    if name != "sprint":
        g = g[g.window.eq("reg")].assign(fast=0)
    groups = {}
    for k, y in g.groupby(["arm", "fast"]):
        y = y.sort_values("idx")
        np.testing.assert_array_equal(y.idx, np.arange(len(y)))
        groups[k] = [
            d.Leg(
                **{col: getattr(row, col) for col in d.Leg._fields if col in y.columns}
            )
            for row in y.itertuples()
        ]
    return groups


def grids():
    for name in ("grid", "expand", "clocks", "sprint"):
        z = arms(name)
        weights = d.WEIGHTS if name in ("grid", "sprint") else offers.ALLOCATION
        for key, (a, b) in d.FAMILY.items():
            for i, j in ((1, 0), (0, 1)) if name == "sprint" else ((0, 0),):
                yield name, key + str(i), z[a, i], z[b, j], weights, None
    for key, k in product(d.FAMILY, balance.BACKS):
        a, b = balance.arms(key, k)
        left, right = (
            [balance.breakout(p, i) for i in range(len(balance.PARAMS))] for p in (a, b)
        )
        # 这里总以慢侧为左，G/K 交换两侧同时反向切换本金份额，账户等价。
        yield "balance", key + "_" + k, left, right, balance.WEIGHTS, None
    prices = spread.inputs()["reg"]
    for name, key in product(("simple", "bridge", "spread"), d.FAMILY):
        if name == "simple":
            pairs = simple.choices(key)
        elif name == "bridge":
            pairs = [bridge.fixed(key, *v) for v in bridge.META]
        else:
            pairs = [spread.build(key, v, prices) for v in spread.META]
        rows = {(p.left, p.right) for p in pairs}
        order = list(dict.fromkeys((p.left, p.right) for p in pairs))
        weights = tuple(dict.fromkeys((p.middle, p.shift, p.span) for p in pairs))
        # 同一组合可能在不同命名下完全重合。先核实每一组都出现全部配比，再去掉完全重复项。
        assert len(set(pairs)) == len(rows) * len(weights)
        yield (
            name,
            key,
            [a for a, b in order],
            [b for a, b in order],
            weights,
            len(pairs),
        )


def setup(t, tr, lo, left, right, weights, specific):
    z = fast.batch(
        t, np.array(left + right, float), lo, "matched", e.blank(t), tr, weights
    )
    m = len(left)
    total = specific if specific else m * len(right) * len(weights)
    if specific:
        keys, ix = np.unique(
            np.column_stack([z.ids[:m], z.ids[m:]]), axis=0, return_index=True
        )
        source = np.column_stack([ix, ix])
    else:
        a, p = np.unique(z.ids[:m], return_index=True)
        b, q = np.unique(z.ids[m:], return_index=True)
        keys = np.column_stack([np.repeat(a, len(b)), np.tile(b, len(a))])
        source = np.column_stack([np.repeat(p, len(q)), np.tile(q, len(p))])
    q = earlier.quarter(z.months * 100 + 1) - earlier.quarter(t.day[lo : lo + 1])[0]
    assert q.min() >= 0 and q.max() <= 14
    return z, keys, source, q, total


def fixed():
    daily = pf.gather("nav")
    panel = daily.pivot(index="day", columns="tag", values="nav")
    assert not panel.isna().values.any()
    days = panel.index.to_numpy()
    x = contributions(days, panel.T.to_numpy())
    stats = pf.overview().loc[panel.columns]
    np.testing.assert_allclose(x[0].sum(axis=1), np.log1p(stats.gain), atol=1.0e-9)
    np.testing.assert_allclose(x[1].sum(axis=1), stats.sharpe, atol=1.0e-9)
    return panel.columns, x


def run(env):
    d.verify("INFERENCE_PLAN.md", PIN)
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    tags, allpaths = fixed()
    sig = exact.signs(15)
    origin = np.zeros(15)
    top = [exact.maxima(panel, origin, False) for panel in allpaths]
    from_accounts = np.array(top).copy()
    first = None
    rng = np.random.default_rng(2026122040)
    start = monotonic()
    check = []
    sizes = []
    volumes = defaultdict(int)
    for name, key, lft, rgt, weights, specific in grids():
        z, ids, src, q, n = setup(t, env.tr, lo, lft, rgt, weights, specific)
        volumes[name] += n
        step = 6000
        local = np.full(2, -np.inf)
        for i in range(0, len(ids), step):
            part = ids[i : i + step]
            x = batch(z.raw, part, q, z.weights, z.days)
            assert np.isfinite(x).all()
            for j in range(2):
                block = x[j]
                if i == 0 and not sizes:
                    small = block[rng.integers(0, len(block), size=79)]
                    np.testing.assert_allclose(
                        exact.maxima(small, origin, False),
                        earlier.brute(small, origin, False, sig),
                        atol=1.0e-10,
                    )
                peaks = exact.envelope(
                    block, origin, False, top[j].reshape(128, 256), 24
                )
                top[j] = peaks.max(axis=0).ravel()
                local[j] = max(local[j], block.sum(axis=1).max())
            if i == 0 or i + step >= len(ids):
                for a, k in (
                    (0, 0),
                    (len(part) - 1, len(weights) - 1),
                    (rng.integers(len(part)), rng.integers(len(weights))),
                ):
                    il, ir = src[i + a]
                    plan = d.Pair(lft[il], rgt[ir], *weights[k])
                    g = env.pair(plan)[0]
                    expected = contributions(g.index.to_numpy(), g.nav.to_numpy())[:, 0]
                    error = np.abs(expected - x[:, a * len(weights) + k, :]).max()
                    assert error < 1.0e-9, (name, key, il, ir, k, error)
                    check.append(
                        dict(
                            grid=name,
                            case=key,
                            left=il,
                            right=ir,
                            weight=k,
                            error=error,
                        )
                    )
        sizes.append(
            dict(
                grid=name,
                case=key,
                count=n,
                compressed=len(ids) * len(weights),
                max_log=local[0],
                max_sr=local[1],
            )
        )
        if name == "grid":
            first = np.array(top).copy()
        print("季度共同符号", name, key, n, round(monotonic() - start, 1), flush=True)
    assert dict(volumes) == COUNT, volumes
    table = []
    scores = []
    arms = {}
    for j, metric in enumerate(RISK):
        for section, array in (
            ("saved", from_accounts),
            ("main", first),
            ("eight", top),
        ):
            arms[metric + "_" + section] = array[j]
        for ref in BASES:
            base = allpaths[j, tags.get_loc(ref)]
            fixed_base = sig @ base
            full = top[j] - fixed_base
            for tag, v in zip(tags, allpaths[j], strict=True):
                r = v - base
                observed = r.sum()
                # 只有该候选的同季差换号；加上全部家族后至少同样难以判为意外。
                solo = ((sig @ r) >= observed - 1.0e-9).mean()
                saved = ((from_accounts[j] - fixed_base) >= observed - 1.0e-9).mean()
                main = ((first[j] - fixed_base) >= observed - 1.0e-9).mean()
                all_chosen = (full >= observed - 1.0e-9).mean()
                assert solo <= saved <= main <= all_chosen
                table.append(
                    dict(
                        tag=tag,
                        metric=metric,
                        base=ref,
                        delta=observed,
                        positive=int((r > 1.0e-9).sum()),
                        p=solo,
                        saved=saved,
                        main=main,
                        eight=all_chosen,
                    )
                )
            scores.append(
                dict(
                    metric=metric,
                    base=ref,
                    best=full[0],
                    fraction=(full >= full[0] - 1.0e-9).mean(),
                    p95=np.quantile(full, 0.95),
                )
            )
    return dict(
        correction=pd.DataFrame(table),
        best=pd.DataFrame(scores),
        summary=pd.DataFrame(sizes),
        check=pd.DataFrame(check),
        envelope=pd.DataFrame(arms),
    ), {"envelope", "correction"}

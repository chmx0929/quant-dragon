"""八组之外纳入资金 907 档、分批局部全网格与所有有逐日日账的标签。共同季度换号仅作选择诊断。"""

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po

from . import combined, compact, family, joint, route, sleeves, suite
from . import design as d
from . import engine as e


@njit(cache=True, parallel=True)
def allocations(x, y, targets):
    nav = np.empty((len(targets), len(x)))
    for i in prange(len(targets)):
        v, _ = po.assemble(x, y, targets[i], True)
        nav[i] = v[:, 0]
    return nav


@njit(cache=True, parallel=True)
def grid(t, tr, lo, rules, items, weights, event):
    nav = np.empty((len(items), len(t.day) - lo))
    for i in prange(len(items)):
        a, b, k = items[i]
        x, y = e.linked(
            t,
            rules[a : a + 1],
            rules[b : b + 1],
            np.zeros(1, np.int32),
            lo,
            len(t.day),
            0,
            0,
            event,
            event,
            tr,
        )
        v, _ = po.assemble(x, y, weights[k, lo:], True)
        nav[i] = v[:, 0]
    return nav


def check(day, nav, known):
    t = family.contributions(day, nav)
    np.testing.assert_allclose(t[0].sum(1), np.log1p(known.gain), atol=1e-9)
    np.testing.assert_allclose(t[1].sum(1), known.sharpe, atol=1e-9)
    return t


def blocks(env):
    ledger = combined.gather("nav").pivot(index="day", columns="tag", values="nav")
    dates = ledger.index.to_numpy()
    cards = ledger.columns
    assert len(cards) == 928 and len(dates) == 887
    base = check(dates, ledger.T.to_numpy(), combined.overview().loc[cards])
    w = sleeves.Weights(env.t)
    lo = env.t.day.searchsorted(d.b.G)
    np.testing.assert_array_equal(dates, env.t.day[lo:])
    table = suite.table("surface", "sleeves")
    items = []
    for tag, rows in table.groupby("tag", sort=False):
        assert rows.label.tolist() == w.labels and tag in route.TAG
        _, _, x, y = env.pair(tag)
        nav = allocations(x, y, w.data(lo, x, y))
        items.append(check(dates, nav, rows))
    assert len(items) == 46
    pair = np.concatenate(items, axis=1)
    group = suite.table("surface", "joint")
    rules = [
        joint.model(r.family, *[int(getattr(r, k)) for k in (*joint.KEYS, "weight")])
        for r in group.itertuples()
    ]
    job = compact.packs(env.t, rules)
    nav = grid(env.t, env.tr, lo, *job, e.blank(env.t))
    split = check(dates, nav, group)
    assert pair.shape == (2, 41722, 15) and split.shape == (2, 18144, 15)
    return cards, base, pair, split


def run(env):
    joint.attach(env)
    cards, base, pair, split = blocks(env)
    print("资金与分批全部路径对齐", flush=True)
    old = suite.table("envelope", "family")
    signs = family.exact.signs(15)
    data, levels, compare = [], {}, []
    for j, k in enumerate(family.RISK):
        envelope = old[k + "_eight"].to_numpy()
        for name, panel in (("labels", base), ("funds", pair), ("joint", split)):
            values = family.exact.maxima(panel[j], np.zeros(15), False)
            assert np.isclose(values[0], panel[j].sum(1).max())
            check = panel[j, :: max(1, panel.shape[1] // 67)]
            np.testing.assert_allclose(
                family.exact.maxima(check, np.zeros(15), False),
                (check @ signs.T).max(0),
                atol=1e-10,
            )
            compare.append(
                dict(
                    metric=k,
                    group=name,
                    count=len(panel[j]),
                    increased=int((values > envelope + 1e-10).sum()),
                    maximum=values[0],
                )
            )
            envelope = np.maximum(envelope, values)
            levels[k + "_" + name] = envelope
        for ref in (*family.BASES, "Q_KK_even"):
            index = cards.get_loc(ref)
            delta = base[j] - base[j, index]
            include = envelope - signs @ base[j, index]
            for i in range(0, len(cards), 64):
                observed = delta[i : i + 64]
                effect = observed.sum(1)
                single = (observed @ signs.T >= effect[:, None] - 1e-9).mean(1)
                full = (include[None, :] >= effect[:, None] - 1e-9).mean(1)
                assert (single <= full).all()
                for n, x in enumerate(observed):
                    tag = cards[i + n]
                    if tag != ref:
                        data.append(
                            dict(
                                tag=tag,
                                base=ref,
                                metric=k,
                                delta=effect[n],
                                positive=int((x > 1e-9).sum()),
                                solo=single[n],
                                corrected=full[n],
                            )
                        )
    result = pd.DataFrame(data)
    for previous in ("challenge", "adversary"):
        a = suite.table("correction", previous)
        z = a.merge(result, on=["tag", "base", "metric"], validate="1:1")
        assert len(z) == len(a)
        np.testing.assert_allclose(z.solo_x, z.solo_y)
        # 旧档 CSV 为 12 位有效数字，回复为准确的符号计数再比较。
        prev = np.rint(z.corrected_x * len(signs))
        np.testing.assert_allclose(prev, z.corrected_x * len(signs), rtol=0, atol=2e-8)
        assert (z.corrected_y * len(signs) >= prev).all()
    return dict(
        correction=result, envelope=pd.DataFrame(levels), summary=pd.DataFrame(compare)
    ), {"envelope", "correction"}

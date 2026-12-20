"""同一首名的委托、晨核中断与双重成交压力。回放后检查现金、触发日和实际股数。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import audit, blend, engine, metrics
from research.multi_v4_20261220.rules import SCENES

from . import allocation_check as ac
from . import basis as b
from . import failures, pause, reports, reprice
from . import portfolio as po
from . import rotation as rt


@njit(cache=True)
def defer_single(t, book, ix, lo, mode):
    """只取消前晚新触发的首次卖单。后续平静提价窗口仍从原定卖日算。"""
    shock = np.zeros((len(t.day), 2), np.int32)
    path = engine.walk(t, book, ix, lo, len(t.day), mode, shock, 3)[1]
    for i in range(lo + 1, len(t.day)):
        if path[i - 1 - lo, 14]:
            shock[i, 1] = -1
            path = engine.walk(t, book, ix, lo, len(t.day), mode, shock, 3)[1]
    return shock


def delayed(a, rule, start, mode):
    t = a.tape
    lo = t.day.searchsorted(start)
    if rule.rooms == 1:
        shock = defer_single(t, *engine.clock(t, rule), lo, SCENES.index(mode))
    else:
        # 旧均衡左边仍可能同时有补充仓。只延误本证券，其余原待卖照常处理。
        shock = np.zeros((len(t.day), 2), np.int32)
        prev = lo
        while True:
            g, log = audit.slow(a, rule, start, mode, shock=shock)
            triggers = np.flatnonzero(g.trigger.to_numpy()[:-1]) + lo + 1
            triggers = triggers[triggers > prev]
            if not len(triggers):
                break
            prev = int(triggers[0])
            names = []
            for df in (log["trades"], log["unclosed"]):
                if "trigger" in df:
                    names.extend(df.loc[df.trigger == t.day[prev - 1], "c"].tolist())
            assert len(names) == g.trigger.iloc[prev - lo - 1]
            shock[prev, 1] = -1 if len(names) == 2 else names[0] + 1
    g, log, error = audit.verify(a, rule, start, mode, shock=shock)
    np.testing.assert_array_equal(
        g.trigger.to_numpy()[:-1] > 0, shock[lo + 1 :, 1] != 0
    )
    for z in (log["trades"], log["unclosed"]):
        for row in z.itertuples():
            if getattr(row, "trigger", 0) > 0:
                due = t.day.searchsorted(row.trigger) + 1
                if due < len(t.day):
                    assert shock[due, 1] in (-1, row.c + 1)
                    assert getattr(row, "sell", 0) in (0, None) or row.sell > t.day[due]
    return g, blend.pack(a, g, log), error, shock


def combined(a, f, q, opts, methods):
    rows = []
    t = a.tape
    for start in (b.G, b.R):
        lo = t.day.searchsorted(start)
        for mode in ("matched", "joint"):
            cache = {}

            def clock(rule):
                if rule not in cache:
                    cache[rule] = delayed(a, rule, start, mode)
                return cache[rule]

            for tag in (
                *b.REF,
                "K",
                "G",
                "K15W",
                "HK",
                "HK15W",
                "Original",
                "WK",
                "Kpair",
                "H_Kpair",
                "GK",
                "H_G50",
                *methods,
            ):
                if tag in q:
                    g, _, error, _ = clock(q[tag])
                else:
                    p = opts.get(tag)
                    if tag == "Original":
                        rules = (q["S2"], q["K"])
                    else:
                        if tag in methods:
                            p = rt.describe(opts, methods[tag])
                        rules = (p.left, p.right)
                    left, right = (clock(r) for r in rules)
                    error = max(left[2], right[2])
                    for x, y in ((left[1], right[1]), (right[1], left[1])):
                        code = t.code[lo:]
                        assert not np.any(
                            (code >= 0)
                            & x.actual
                            & (y.positions[np.arange(len(code)), code] > 0)
                        )
                    if tag == "Original":
                        g = blend.combine(left[1], right[1], 0.5, True)[0]
                    else:
                        x, y, c = po.independent(
                            t,
                            *po.clocks(t, p),
                            lo,
                            len(t.day),
                            SCENES.index(mode),
                            left[3],
                            right[3],
                        )
                        assert not c
                        for xx, d in ((x, left), (y, right)):
                            np.testing.assert_allclose(xx[:, :20], d[0], atol=1.0e-9)
                        weights = (
                            ac.switches(a, f, methods[tag], start)[:, 0].copy()
                            if tag in methods
                            else np.full(len(x), p.share)
                        )
                        z, res = po.assemble(x, y, weights, True)
                        g = pd.DataFrame(z, columns=po.DAYS, index=left[0].index)
                        measured = metrics.measure(g)
                        np.testing.assert_allclose(
                            res, [measured[k] for k in po.FIELDS], atol=1.0e-9
                        )
                cash = g.cash.shift(fill_value=1.0)
                assert (g.used <= cash + 1.0e-10).all()
                np.testing.assert_allclose(
                    g.cash, cash - g.used + g.release, atol=1.0e-10
                )
                if mode == "matched":
                    true = (
                        rt.view(a, f, opts, methods[tag], start, "late")[0]
                        if tag in methods
                        else reports.view(a, q, opts, tag, start, "late")[0]
                    )
                    fields = ["nav", "cash", "held", "sold", "won", "bought"]
                    np.testing.assert_allclose(g[fields], true[fields], atol=1.0e-10)
                for result in metrics.years(g):
                    rows.append(
                        dict(
                            tag=tag,
                            origin=start,
                            mode=mode + "_late",
                            error=error,
                            **result,
                        )
                    )
    return pd.DataFrame(rows)


@njit(cache=True, parallel=True)
def rerun(t, bl, br, lo, events, length, together, w):
    data = np.empty((len(events), 7))
    for i in prange(len(events)):
        x, y, _, _ = pause.rerun(t, bl, br, lo, events[i], length, together)
        z = po.assemble(x, y, w, True, False)[1]
        for j, h in enumerate((0, 1, 5, 6, 7, 3, 2)):
            data[i, j] = z[h]
    return data


def pressure(a, f, opts, methods):
    t = a.tape
    lo = t.day.searchsorted(b.G)
    rows = []
    for kind, events, d, omit in pause.schedule(t, b.G):
        for tag, series in methods.items():
            p = rt.describe(opts, series)
            params = ac.switches(a, f, series, b.G)
            assert not params[:, 1].any()
            use = params[:, 0].copy()
            for length, together in ((0, False), (2, False), (-1, False), (-1, True)):
                zz = rerun(
                    t,
                    pause.expanded(p.left),
                    pause.expanded(p.right),
                    lo,
                    events,
                    length,
                    together,
                    use,
                )
                if not length:
                    baseline = zz
                    np.testing.assert_allclose(
                        zz, ac.scenario(a, f, opts, series, events), atol=1.0e-9
                    )
                for label, mask in (
                    ("all", np.ones(len(events), bool)),
                    ("exclude", omit),
                ):
                    z = zz[mask]
                    worst = np.flatnonzero(mask)[np.argmax(z[:, 1])]
                    rows.append(
                        dict(
                            filter=label,
                            length=length,
                            together=together,
                            first=t.day[d[worst, 0]] if d[worst, 0] else 0,
                            second=t.day[d[worst, 1]] if d[worst, 1] else 0,
                            mean=z[:, 0].mean(),
                            more=(z[:, 0] > baseline[mask, 0] + 1.0e-10).mean(),
                            larger=(z[:, 1] > baseline[mask, 1] + 1.0e-10).mean(),
                            **failures.quant(tag, "matched", kind, z),
                        )
                    )
                    if kind == "two" and label == "all":
                        pause.verify(a, p, lo, events[worst], length, together)
        print("中断核对", kind, flush=True)
    return pd.DataFrame(rows)


def unify(a, f, opts, methods):
    rows = []
    for tag, series in methods.items():
        p = rt.describe(opts, series)
        for start in (b.G, b.MAIN, b.R):
            use = ac.switches(a, f, series, start)[:, 0].copy()
            for mode in ("matched", "direct", "five", "joint", "late"):
                ref = rt.view(a, f, opts, series, start, mode)[1]
                for policy in ("split", "strict", "loose"):
                    result = reprice.uniform(
                        a,
                        p,
                        start,
                        mode,
                        policy,
                        start == b.G and mode in ("matched", "joint"),
                        targets=use,
                    )
                    if policy == "split":
                        np.testing.assert_allclose(
                            [result[k] for k in po.FIELDS], ref, atol=1.0e-9
                        )
                    rows.append(dict(tag=tag, origin=start, mode=mode, **result))
    return pd.DataFrame(rows)

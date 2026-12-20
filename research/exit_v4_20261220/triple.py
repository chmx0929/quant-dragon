"""同时漏买任意三天。按已经发生的拒单保留路径，下一天是否本应成交只能在该路径上重新计算。"""

from __future__ import annotations

from itertools import combinations
from math import comb
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po

from . import design as d
from . import engine as e
from . import legacy, partial, route
from . import shocks as sh

TARGETS = (*d.OLD, *route.CORE, *route.GROUP)
REFERENCES = ("v4", "Four_H_Kpair", "Four_H_G50")
RADIX = 256


@njit(cache=True, parallel=True)
def outcomes(t, first, last, idx, w, lo, tr, buys, levels, original, final):
    active = np.zeros((len(levels) if not final else 1, len(buys)), np.bool_)
    result = np.zeros((len(levels), 7))
    for j in prange(len(levels)):
        event = np.zeros((len(t.day), 4), np.int32)
        code = levels[j]
        for _ in range(3):
            if not code:
                break
            unit = code % RADIX
            code = code // RADIX
            event[buys[unit - 1], 0] = -1
        if original:
            if final:
                z = legacy.original(t, first, last, lo, 0, event, event)
                for c in range(7):
                    result[j, c] = z[c]
            else:
                x, y, _ = po.independent(
                    t, first, idx, last, idx, lo, len(t.day), 0, event, event
                )
                for k in range(len(buys)):
                    i = buys[k] - lo
                    active[j, k] = x[i, 7] > 0 or y[i, 7] > 0
        else:
            x, y = e.linked(t, first, last, idx, lo, len(t.day), 0, 0, event, event, tr)
            if final:
                _, r = po.assemble(x, y, w[lo:], True, False)
                for c, col in enumerate((0, 1, 2, 3, 6, 5, 7)):
                    result[j, c] = r[col]
            else:
                for k in range(len(buys)):
                    i = buys[k] - lo
                    active[j, k] = x[i, 7] > 0 or y[i, 7] > 0
    return active, result


def solve(jobs, tag, triples, base):
    t = jobs.t
    old = tag == "Original"
    if old:
        t = jobs.env.a.tape
        a = jobs.env.q
        spec = (
            np.array([a["S2"]], float),
            np.array([a["K"]], float),
            np.zeros(1, np.int32),
            np.full(len(t.day), 0.5),
        )
    else:
        spec = jobs.spec[tag]
    levels = np.zeros(1, np.int64)
    pos = np.zeros(len(triples), np.int64)
    # 假如一次“失联”发生在没有实际买入的日子，报价、现金、选股历史及后续状态不变。
    # 只复用这种确定相同的账，三天均作用于各自之前实际生成的状态。
    for j in range(3):
        active, _ = outcomes(
            t, *spec, jobs.lo, jobs.env.tr, jobs.buys, levels, old, False
        )
        nxt = triples[:, j]
        prefix = levels[pos]
        seq = np.where(active[pos, nxt], prefix * RADIX + nxt + 1, prefix)
        levels, pos = np.unique(seq, return_inverse=True)
    _, vals = outcomes(t, *spec, jobs.lo, jobs.env.tr, jobs.buys, levels, old, True)
    assert len(levels) > 1
    if levels[0] == 0:
        np.testing.assert_allclose(vals[0], base, atol=1.0e-9, rtol=1.0e-9)
    return vals[pos], len(levels)


def verify(jobs, tag, triples, values, indices):
    ev = jobs.empty(len(indices))
    ev[np.arange(len(ev))[:, None], jobs.buys[triples[indices]], 0] = -1
    check = jobs.many(tag, ev)
    np.testing.assert_allclose(check, values[indices], rtol=1.0e-10, atol=1.0e-9)
    for i in range(2):
        jobs.compare(tag, "matched", ev[i], check[i])
    return float(np.abs(check - values[indices]).max())


def run(env):
    d.verify("ROUTE_PLAN.md", route.PIN)
    route.attach(env)
    partial.restored(env)
    return test(env, TARGETS)


def test(env, targets):
    jobs = sh.Tests(env, targets)
    count = len(jobs.buys)
    assert count < RADIX and count == 134
    triples = np.array(list(combinations(range(count), 3)), np.int32)
    assert len(triples) == comb(count, 3)
    print("日期组合", len(triples), flush=True)
    tables, extreme, confront, checks = [], [], [], []
    reference = {}
    start = monotonic()
    rng = np.random.default_rng(213372020)
    assert set(REFERENCES) <= set(targets)
    for j, tag in enumerate(dict.fromkeys((*REFERENCES, *targets))):
        v = jobs.restate(tag, jobs.fresh)
        values, size = solve(jobs, tag, triples, v)
        if tag in REFERENCES:
            reference[tag] = values
        for ref in REFERENCES:
            if ref not in reference or ref == tag:
                continue
            matched = reference[ref]
            row = dict(tag=tag, base=ref)
            for k, col in enumerate(sh.FIELDS[:5]):
                diff = (values[:, k] - matched[:, k]) * (-1.0 if col == "dd" else 1.0)
                row[col + "_above"] = (diff > 1.0e-9).mean()
                row[col + "_equal"] = (np.abs(diff) <= 1.0e-9).mean()
                row[col + "_median"] = np.median(diff)
            confront.append(row)
        dates = []
        for goal, k, sign in (
            ("gain", 0, 1),
            ("dd", 1, -1),
            ("sr", 4, 1),
            ("win", 2, 1),
        ):
            i = (sign * values[:, k]).argmin()
            dates.append(i)
            record = dict(
                tag=tag,
                goal=goal,
                days=" ".join(map(str, env.t.day[jobs.buys[triples[i]]])),
                **dict(zip(sh.FIELDS, values[i], strict=True)),
            )
            for ref, stats in reference.items():
                record.update(
                    {
                        ref + "_" + col: stats[i, k]
                        for k, col in enumerate(sh.FIELDS[:5])
                    }
                )
            extreme.append(record)
        use = np.r_[dates, 0, len(triples) - 1, rng.integers(0, len(triples), 128)]
        diff = verify(jobs, tag, triples, values, use)
        checks.append(dict(tag=tag, paths=size, tests=len(use), error=diff))
        tables.append(
            dict(
                tag=tag,
                affected=int(((np.abs(values - v) > 1.0e-9).any(axis=1)).sum()),
                **sh.envelope(values),
            )
        )
        if j % 5 == 0:
            print(tag, j, round(monotonic() - start, 1), flush=True)
    return dict(
        worst=pd.DataFrame(extreme),
        summary=pd.DataFrame(tables),
        cross=pd.DataFrame(checks),
        relative=pd.DataFrame(confront),
    ), set()

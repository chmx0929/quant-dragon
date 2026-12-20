"""晨核异常后暂缓新增的反证。只看实际中断和本来应申报的订单，绝不看当天会不会穿价。"""

from __future__ import annotations

from hashlib import sha256
from itertools import combinations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220 import audit, blend, metrics

from . import basis as b
from . import failures as fail
from . import portfolio as po

PIN = "9dcc39b1e7156bb8a27c518f749a00fedce1e0ea470d5aba4ef311b26f100c24"
TAGS = ("W", "K", "G", "WK", "GK", "G30", "Kpair", "size_peak_score")
LENGTHS = (0, 1, 2, 3, 5, 10, -1)
KNOWN = (20241211, 20250218)


def expanded(rule):
    return np.array([rule, rule._replace(base=0.0)], float)


def pair(tag, q, opts):
    if tag in q:
        return b.Pair(q[tag], q[tag])
    p = opts[tag]
    assert not isinstance(p.left, dict) and p.reset and p.policy == "fixed"
    return p


@njit(cache=True)
def rerun(t, bl, br, lo, shock, length, together):
    n = len(t.day)
    ix = np.zeros(n, np.int32)
    iy = np.zeros(n, np.int32)
    x, y, _ = po.independent(t, bl, ix, br, iy, lo, n, 0, shock, shock)
    if length:
        for i in range(lo + 1, n):
            if shock[i, 0] != -1:
                continue
            # 只取前一晚应申报的新增，排除对方前夜持有同一证券。
            j = i - 1 - lo
            u = x[j, 6] > 0 and y[j, 20] == 0
            v = y[j, 6] > 0 and x[j, 20] == 0
            if not (u or v):
                continue
            risk = int(t.leg[i - 1]) + 2
            l0 = (length if length > 0 else int(bl[0, risk])) if u else 0
            l1 = (length if length > 0 else int(br[0, risk])) if v else 0
            if together:
                l0 = l1 = max(l0, l1)
            ix[i : i + l0] = 1
            iy[i : i + l1] = 1
            # 用零预算禁止对应晚间新增。只影响这些晚间提交的计划，旧仓仍按原计划卖出。
            x, y, _ = po.independent(t, bl, ix, br, iy, lo, n, 0, shock, shock)
    return x, y, ix, iy


@njit(cache=True, parallel=True)
def batch(t, bl, br, lo, events, length, together, share):
    use = np.full(len(t.day) - lo, share)
    y = np.empty((len(events), 7))
    for i in prange(len(events)):
        u, v, _, _ = rerun(t, bl, br, lo, events[i], length, together)
        z = po.assemble(u, v, use, True, False)[1]
        for h, j in enumerate((0, 1, 5, 6, 7, 3, 2)):
            y[i, h] = z[j]
    return y


def schedule(t, start):
    lo = t.day.searchsorted(start)
    ix = fail.calendar(t, start)
    d = np.array(list(combinations(ix, 2)), int)
    bad = t.day.searchsorted(KNOWN)
    selected = np.zeros(len(t.day), bool)
    selected[bad] = True
    events = np.zeros((len(d), len(t.day), 2), np.int8)
    events[np.arange(len(d))[:, None], d, 0] = -1
    yield "two", events, d, ~selected[d].any(axis=1)
    if start == b.G:
        for n in (1, 5):
            event = np.zeros((len(t.day) - lo, len(t.day), 2), np.int8)
            days = np.arange(lo, len(t.day))
            for j, k in enumerate(days):
                event[j, k : k + n, :] = -1
            yield f"block{n}", event, np.c_[days, days], ~event[:, bad, 0].any(axis=1)
    rng = np.random.default_rng(fail.SEED)
    draw = rng.random((4096, len(t.day) - lo))
    for r in (5, 10):
        ev = np.zeros((len(draw), len(t.day), 2), np.int8)
        ev[:, lo:, :] = -np.int8((draw < r / 100)[:, :, None])
        yield f"miss{r}", ev, np.zeros((len(draw), 2), int), ~ev[:, bad, 0].any(axis=1)


def verify(a, p, lo, event, length, together):
    # 不把暂停作为成交。另一套 Python 账逐个检查信号晚时间与暂停资格。
    t = a.tape
    x, y, u, v = rerun(
        t, expanded(p.left), expanded(p.right), lo, event, length, together
    )
    details = []
    for expected, rule, idx in ((x, p.left, u), (y, p.right, v)):
        book = {int(t.day[lo]): rule}
        book.update(
            {
                int(t.day[d]): (rule if not idx[d] else rule._replace(base=0.0))
                for d in np.flatnonzero(np.diff(idx)) + 1
            }
        )
        g, h = audit.slow(a, book, int(t.day[lo]), shock=event)
        np.testing.assert_allclose(g, expected[:, :20], rtol=1.0e-10, atol=1.0e-9)
        details.append(blend.pack(a, g, h))
    g, z, _ = blend.combine(*details, p.share, True)
    test = metrics.measure(g)
    result = batch(
        t,
        expanded(p.left),
        expanded(p.right),
        lo,
        event[None, :, :],
        length,
        together,
        p.share,
    )
    np.testing.assert_allclose([test[k] for k in fail.FIELDS], result[0], atol=1.0e-10)
    return z


def run(a, q, opts):
    assert (
        sha256(
            (b.HERE / "OUTAGE_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    t = a.tape
    rows = []
    logs = []
    for origin in (b.G, b.R, b.MAIN):
        lo = t.day.searchsorted(origin)
        for kind, x, d, omit in schedule(t, origin):
            for tag in TAGS:
                p = pair(tag, q, opts)
                for together in (False, True) if tag not in q else (False,):
                    for length in LENGTHS:
                        if not length and together:
                            continue
                        z = batch(
                            t,
                            expanded(p.left),
                            expanded(p.right),
                            lo,
                            x,
                            length,
                            together,
                            p.share,
                        )
                        if not length:
                            baseline = z
                            if origin == b.G:
                                check = fail.scenario(a, q, opts, tag, x)
                                np.testing.assert_allclose(baseline, check, atol=1.0e-9)
                        for rule, mask in (
                            ("all", np.ones(len(x), bool)),
                            ("exclude", omit),
                        ):
                            sub = z[mask]
                            base = baseline[mask]
                            worst = np.flatnonzero(mask)[np.argmax(sub[:, 1])]
                            rows.append(
                                dict(
                                    origin=origin,
                                    filter=rule,
                                    length=length,
                                    together=together,
                                    first=t.day[d[worst, 0]] if d[worst, 0] else 0,
                                    second=t.day[d[worst, 1]] if d[worst, 1] else 0,
                                    more=np.mean(sub[:, 0] > base[:, 0] + 1e-10),
                                    less=np.mean(sub[:, 0] < base[:, 0] - 1.0e-10),
                                    safer=np.mean(sub[:, 1] < base[:, 1] - 1.0e-10),
                                    larger=np.mean(sub[:, 1] > base[:, 1] + 1.0e-10),
                                    **fail.quant(tag, "matched", kind, sub),
                                )
                            )
                        if (
                            origin == b.G
                            and kind == "two"
                            and tag in ("WK", "G30", "Kpair")
                            and length in (0, 2, -1)
                        ):
                            k = int(np.flatnonzero((t.day[d] == KNOWN).all(axis=1))[0])
                            z0 = verify(a, p, lo, x[k], length, together)
                            logs.append(
                                z0.assign(tag=tag, length=length, together=together)
                            )
            print("晨核中断", origin, kind, len(x), flush=True)
    return dict(
        pauses=pd.DataFrame(rows), replacements=pd.concat(logs, ignore_index=True)
    )

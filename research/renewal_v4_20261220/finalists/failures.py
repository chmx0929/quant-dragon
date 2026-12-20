"""在首根及第五根分钟估值下，把买卖失败施加在每个实际日期组合上。"""

from __future__ import annotations

from itertools import combinations, product
from math import comb

import numpy as np
import pandas as pd
from numba import njit, prange

from research.rotation_v4_20261220 import rules as previous
from research.rotation_v4_20261220.inputs import Feed

from .. import account, omission, rules
from .. import common as c
from ..inputs import DIRECT, OLD
from . import library as lib
from .intraday import ENGINE, FAST, MODES, PREV, V0, expanded

PANEL = ("v4", "L45_U", "GH45", "GH40", "FI", "F", "F85")


@njit(parallel=True)
def batch(t, aux, arms, funds, idx, lo, old, mode, events, z):
    blank = np.empty((0, 0, 0))
    day = np.empty((0, 0))
    empty = np.empty(0)
    for j in prange(len(events)):
        # 每次从全新账户启动，不把前一情景的侵入项留给下一情景。
        flat = np.zeros((len(t.day), 11), np.int32)
        for i, col in events[j]:
            flat[i, col] = -1
        feed = Feed(t, aux[0], aux[1], aux[2], aux[3], aux[4])
        if old:
            V0(
                feed,
                arms,
                funds,
                idx,
                lo,
                len(t.day),
                mode,
                0,
                flat,
                z[j],
                day,
                blank,
                blank,
                empty,
            )
        else:
            ENGINE(
                feed,
                arms,
                funds,
                idx,
                lo,
                len(t.day),
                mode,
                0,
                flat,
                z[j],
                day,
                blank,
                blank,
                empty,
            )


def trials(s, b):
    candidates = omission.cards(s, b)
    dates = np.arange(s.lo(b), len(s.days))
    for degree in [1, 2, 3] if b == DIRECT else [1, 2]:
        ids = omission.rows(candidates, degree)
        yield f"buy{degree}", np.ascontiguousarray(ids[:, :, :2])
    for day_group in ("cross", "outage"):
        if day_group == "cross":
            result = np.zeros((len(candidates) * len(dates), 2, 2), np.int32)
            result[:, :, 0] = np.array(list(product(candidates, dates)))
            result[:, 1, 1] = 1
        else:
            if b != DIRECT:
                continue
            result = np.zeros((comb(len(dates), 2), 4, 2), np.int32)
            result[:, :, 0] = np.repeat(
                np.array(list(combinations(dates, 2))), 2, axis=1
            )
            result[:, 1::2, 1] = 1
        yield day_group, result


def evaluate(s, k, p, b, mode, ev):
    old = k in OLD
    if old:
        left, right, w, ix = previous.book(s.t, p)
        book = np.stack([left, right], axis=1)
    else:
        q, ix = rules.book(s.t, p)
        book, w = account.split(q)
    z = np.empty((len(ev), account.NSTAT))
    batch(s.t, s.feed[1:], book, w, ix, s.lo(b), old, MODES[mode][0], ev, z)
    assert np.isfinite(z).all() and MODES[mode][1] == 0
    runner = PREV if old else FAST
    for i in {0, len(ev) - 1, z[:, 0].argmin(), z[:, 1].argmax()}:
        fault = account.faults(s.t)
        fault[ev[i, :, 0], ev[i, :, 1]] = -1
        stat = runner(s, p, b, mode, shock=fault)[0]
        np.testing.assert_allclose(stat, z[i], atol=1e-8, rtol=0)
    return runner(s, p, b, mode)[0], z[:, :5].copy()


def names(s, ev, ix):
    return " ".join(("S" if col else "B") + str(s.days[i]) for i, col in ev[ix])


def run(data, raw, config):
    full = expanded(c.strict(data), raw)
    panels = {k: (s, p) for k, s, p in lib.books(full, config)}
    out = c.collection()
    for b in lib.CUTS:
        for mode in ("minute", "fifth"):
            for name, ev in trials(full, b):
                refs = {}
                for k in PANEL:
                    s, p = panels[k]
                    stat, z = evaluate(s, k, p, b, mode, ev)
                    g = z[:, 0]
                    changed = abs(g - stat.gain) > 1e-9
                    info = dict(start=b, mode=mode, tag=k, kind=name, cases=len(ev))
                    out["minimum"].append(
                        dict(
                            **info,
                            affected=changed.sum(),
                            base=stat.gain,
                            worst=np.min(g),
                            dd_max=z[:, 1].max(),
                            lower_bound=names(s, ev, g.argmin()),
                            max_risk=names(s, ev, z[:, 1].argmax()),
                        )
                    )
                    if name == "buy1":
                        out["singles"].append(
                            pd.DataFrame(z, columns=omission.FIELDS).assign(
                                **info,
                                day=s.days[ev[:, 0, 0]],
                                symbol=s.names[s.t.code[ev[:, 0, 0] - 1]],
                            )
                        )
                    for ref, (old, r, delta) in refs.items():
                        gap = g - r[:, 0]
                        active = changed | delta
                        j = gap.argmin()
                        out["relative"].append(
                            dict(
                                **info,
                                ref=ref,
                                affected=active.sum(),
                                losses=(gap < -1e-9).sum(),
                                wins=(gap > 1e-9).sum(),
                                losses_alone=(g < old.gain - 1e-9).sum(),
                                own_affected=changed.sum(),
                                min_gap=gap[j],
                                account=g[j],
                                counter=r[j, 0],
                                joint=names(s, ev, j),
                                sr_above=(z[active, 4] > r[active, 4] + 1e-9).mean(),
                                dd_below=(z[active, 1] < r[active, 1] - 1e-9).mean(),
                            )
                        )
                    if k in ("v4", "L45_U", "GH45"):
                        refs[k] = (stat, z, changed)
                print("逐日成交故障", b, mode, name, len(ev), flush=True)
    return c.join(out)

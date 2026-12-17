"""Rebuild all numerical market gates at the production cutoff, retaining exact breadth values."""

from __future__ import annotations

from time import monotonic
import numpy as np
import pandas as pd
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from online.a21337 import model
from . import baseline as b, independent, exact_inputs
from .data import END, OUT, tape, put, digest


def run():
    set_num_threads(6)
    a = tape(END)
    m = b.history(a)
    get, codes = independent.raw_source(END)
    ix = a.codes.searchsorted(codes)
    assert np.array_equal(a.codes[ix], codes)
    start = int(a.days.searchsorted(b.COMMON))
    rows = []
    changes = []
    counts = []
    ranks = []
    perf = monotonic()
    with threadpool_limits(limits=4, user_api="blas"):
        for t in range(start, a.n):
            d = a.days[t]
            cal, raw, master, stub = get(d)
            p = model.build(cal, raw, master, stub)
            assert p.day == d and np.array_equal(p.valid, a.valid[t, ix])
            q = m.iloc[t]
            orig = dict(
                above20=float(q.above20),
                market_vol=float(q.market_vol),
                advance=float(q.advance),
                limit_up=int(q["count"]),
                sentiment=int(q.score),
            )
            new = {
                **orig,
                **{k: p.market[k] for k in ("above20", "market_vol", "advance")},
            }
            prev = model.branch(orig)
            actual = model.branch(new)
            assert np.isclose(orig["advance"], new["advance"], atol=1.0e-9, rtol=1.0e-9)
            assert np.isclose(
                orig["market_vol"], new["market_vol"], atol=1.0e-9, rtol=1.0e-9
            )
            allowed = a.eligible[t, ix]
            changes.append(exact_inputs.differences(a, t, ix, p.features))
            for branch in model.cfg.BRANCHES.values():
                x = model.rank(p.features, allowed, branch)
                y = model.rank(a.features[t, ix], allowed, branch)
                if x[0] != y[0]:
                    ranks.append([d, branch.name, x[0], y[0]])
                if x[2] != y[2]:
                    counts.append([d, branch.name, x[2], y[2]])
            rows.append(
                dict(
                    day=d,
                    old_above20=orig["above20"],
                    old_vol=orig["market_vol"],
                    old_advance=orig["advance"],
                    **new,
                    base=p.market["market_size"],
                    valid=int(p.valid.sum()),
                    branch=actual[0].buy,
                    gate=actual[1],
                    changed=prev != actual,
                )
            )
            if len(rows) % 120 == 0 or len(rows) == 1:
                print(d, len(rows), round(monotonic() - perf, 1), flush=True)
    file = OUT / "market_recent.csv"
    data = pd.DataFrame(rows)
    data.to_csv(file, index=False)
    precision = exact_inputs.store("recent", a, changes)
    meta = dict(
        precision=precision,
        funnel=counts,
        rank_changed=ranks,
        first=data.day.iloc[0],
        last=data.day.iloc[-1],
        days=len(data),
        branch_ranks=2 * len(data),
        market_sha=digest(file),
        switched=data.day[data.changed].tolist(),
        precise=int((abs(data.old_above20 - data.above20) > 1.0e-9).sum()),
        max_stocks=int(np.rint(abs(data.old_above20 - data.above20) * data.base).max()),
    )
    put(OUT / "market_recent.json", meta)
    print(meta["days"], precision, len(counts), len(ranks), flush=True)


if __name__ == "__main__":
    run()

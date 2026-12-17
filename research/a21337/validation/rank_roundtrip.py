"""Rebuild both ranking branches for the final eligibility masks from truncated raw sessions.

Pre-listing columns and future delisting dates are removed. National limit-up and
sentiment data are supplied from the separately audited national series. All
other market gates are recalculated by the shipped engine.
"""

from __future__ import annotations

from time import monotonic
import numpy as np
import pandas as pd
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from config import a21337 as cfg
from online.a21337 import model
from . import settled, independent
from .data import END, digest, put


def run():
    set_num_threads(5)
    a, s, _, _, root, _, _ = settled.context(False)
    get, _ = independent.raw_source(END)
    start = int(a.days.searchsorted("20220101"))
    result = []
    started = monotonic()
    for t in range(start, a.n):
        day = str(a.days[t])
        cal, raw, master, stub = get(day)
        assert max(raw) == day == cal["sessions"][-1]
        current = master.loc[master.list_date <= day].copy()
        current.loc[current.delist_date > day, "delist_date"] = ""
        current["name"] = current.index
        panel = model.build(cal, raw, current, stub)
        ix = a.codes.searchsorted(panel.codes)
        assert np.array_equal(a.codes[ix], panel.codes)
        assert np.array_equal(panel.valid, a.valid[t, ix])
        assert int(panel.valid.sum()) == int(a.valid[t].sum())
        market = a.market.iloc[t]
        delta = max(
            abs(panel.market[k] - float(market[k]))
            for k in ("market_vol", "above20", "advance")
        )
        assert delta < 1e-12, (day, "market", delta)
        leg, gate = model.branch(
            {
                **panel.market,
                "sentiment": int(market.score),
                "limit_up": int(market["count"]),
            }
        )
        assert leg.buy == s[3][t] and gate == s[1][0, t]
        row = dict(
            day=day,
            branch=leg.buy,
            gate=gate,
            delta=delta,
            eligible=int(a.eligible[t].sum()),
            base=int(panel.valid.sum()),
        )
        for choice in cfg.BRANCHES.values():
            j, actual, counts = model.rank(panel.features, a.eligible[t, ix], choice)
            k, saved, other = model.rank(a.features[t], a.eligible[t], choice)
            assert (panel.codes[j] if j >= 0 else None) == (
                a.codes[k] if k >= 0 else None
            ), (day, choice.buy, j, k)
            assert counts == other, (day, counts, other)
            if j >= 0:
                assert np.isclose(actual, saved, rtol=1e-8, atol=1e-8), (
                    day,
                    actual,
                    saved,
                )
            if choice == leg:
                assert s[0][0, t, 0] == (k if gate else -1)
            row[str(choice.buy)] = int(counts["technical"])
        result.append(row)
        if len(result) == 1 or len(result) % 100 == 0:
            print(day, len(result), round(monotonic() - started, 1), flush=True)
    frame = pd.DataFrame(result)
    path = root / "rank_roundtrip.csv"
    frame.to_csv(path, index=False)
    summary = dict(
        fingerprint=cfg.FINGERPRINT,
        begin=frame.day.min(),
        end=frame.day.max(),
        days=len(frame),
        compared=2 * len(frame),
        eligible=int(frame.eligible.sum()),
        max_delta=frame.delta.max(),
        source=digest(path),
    )
    put(root / "rank_roundtrip.json", summary)
    print(summary)


if __name__ == "__main__":
    with threadpool_limits(limits=3, user_api="blas"):
        run()

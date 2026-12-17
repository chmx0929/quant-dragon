"""Apply the already selected deployment to 2011–16. No fitting, swapping or ranking variants.

Only for backward era stress. Both sentiment and opening data in these years
are reconstructions. Announcement dates are bounded, not exchange snapshots.
"""

from __future__ import annotations

import argparse
import numpy as np

from . import baseline as b, execution as ex, evidence as ev, reconcile, sizing, lock
from . import distant_source as source, distant_panel as panel
from .data import digest, put, OUT
from ..tuned2026 import model

HOME = panel.HOME


def inputs(a, start):
    """Use only the frozen closing rules. The trading account never supplies a feature."""
    n = a.n
    ranks = np.full((1, n, 1), -1, np.int16)
    active = np.zeros((1, n), bool)
    legs = np.zeros(n, np.int32)
    technical = np.zeros(n, np.int32)
    config = np.broadcast_to([0, 0, 1, 0, 1, 0, 0, 0, 0, 10000], (1, n, 10)).astype(
        np.int32
    )
    for t in range(int(a.days.searchsorted(start)), n):
        q = a.market.iloc[t]
        leg, gate = model.branch(
            dict(
                above20=float(q.above20),
                advance=float(q.advance),
                market_vol=float(q.market_vol),
                sentiment=int(q.score),
                limit_up=int(q["count"]),
            )
        )
        active[0, t] = gate
        legs[t] = leg.buy
        config[0, t, 4:6] = [leg.hold, leg.trail]
        if gate:
            j, _, counts = model.rank(a.features[t], a.eligible[t], leg)
            technical[t] = counts["technical"]
            ranks[0, t, 0] = j
    return ranks, active, config, legs, technical


def summary(a, s, start, end):
    df, records = b.run(a, s, start, end)
    details = ev.ledger(a, records, dict(ask=b.SALE), mode=ex.RANGE)
    details["branch"] = s[3][records[:, 0].astype(int)]
    details["choices"] = s[4][records[:, 0].astype(int)]
    info = ev.summarize_path(df)
    info["trades"] = ev.trading(details, df)
    assert info["trades"]["closed"] == info["total"]["n"]
    info["proof"] = reconcile.replay(a, *s[:3], start, end, offer=b.SALE, mode=ex.RANGE)
    info["stress"] = {}
    for name, mode in [
        ("one_tick", ex.RANGE_TICK),
        ("delay", ex.RANGE_DELAY),
        ("no_reopen", ex.RANGE_DEFER),
        ("no_improvement", ex.ADVERSE),
        ("touch", ex.RANGE_TOUCH),
    ]:
        variant, _ = b.run(a, s, start, end, mode)
        info["stress"][name] = ev.summary(variant)
    info["order_violations"] = dict(
        t_plus_one=int(((details.exit != "") & (details.exit <= details.entry)).sum()),
        risk=int((details.buy.gt(0) & ~details.eligible_morning).sum()),
    )
    assert not any(info["order_violations"].values())
    info["meta"] = dict(
        through=end,
        proxy=True,
        start=start,
        capital=digest(sizing.FILE),
        inputs=digest(HOME / "manifest.json"),
        method=sizing.method(),
        selector="tuned2026",
    )
    print(start, info["total"], flush=True)
    for year, row in info["annual"].items():
        print(year, row["n"], round(row["gain"], 4), round(row["dd"], 4), flush=True)
    df.to_csv(HOME / "daily.csv", index=False)
    details.to_csv(HOME / "orders.csv", index=False)
    put(HOME / "report.json", info)
    return info


def test():
    from . import decision_path

    lock.verified()
    method = sizing.method()
    a = panel.historical()
    assert a.days[-1] == source.END and method == "fixed_5000"
    s = sizing.adjust(a, inputs(a, panel.START), method)
    info = summary(a, s, panel.START, source.END)
    result = decision_path.review(a, s, a.market, panel.START, source.END)
    put(
        OUT / "historical_path.json",
        dict(
            total=info["total"],
            annual=info["annual"],
            proof=result,
            method=method,
            stress=info["stress"],
            metadata=info["meta"],
        ),
    )


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    test()

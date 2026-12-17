"""A21337 tuned2026. Reconstruct decisions from the frozen close and vary only order handling."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .data import PREV, OUT, tape, put
from . import ladder, execution as ex


def inputs(a):
    from research.a21337.tuned2026 import model

    p = np.full((1, a.n, 1), -1, np.int16)
    gate = np.zeros((1, a.n), np.bool_)
    plans = np.broadcast_to(np.array([0, 0, 1, 0, 1, 0, 0, 0, 0, 10000]), (a.n, 10)).copy()
    for i in range(int(a.days.searchsorted("20220101")), a.n):
        row = a.market.iloc[i]
        m = dict(
            above20=float(row.above20),
            advance=float(row.advance),
            market_vol=float(row.market_vol),
            sentiment=int(row.score),
            limit_up=int(row["count"]),
        )
        leg, opened = model.branch(m)
        assert leg.cap == 0 and leg.buy in (2903, 1277)
        if opened:
            j, _, _ = model.rank(a.features[i], a.eligible[i], leg)
            p[0, i, 0] = j
        gate[0, i] = opened
        plans[i, 4:6] = (leg.hold, leg.trail)
    return p, gate, plans[None]


def history(a, begin="20220101"):
    nav = pd.read_csv(PREV / "nav.csv", dtype={"day": str})
    nav = nav[nav.model.eq("tuned2026") & nav.day.between(begin, a.days[-1])].copy()
    assert np.array_equal(nav.day.to_numpy(), a.days[a.days >= begin])
    x = nav.nav.to_numpy(float)
    return dict(
        n=int(nav.n.sum()),
        w=int(nav.w.sum()),
        nav=float(x[-1]),
        dd=float((1 - x / np.maximum.accumulate(np.r_[1, x])[1:]).max()),
    )


def compare(a, start="20220101", save=False):
    p, g, rows = inputs(a)
    out = {}
    if start == "20220101":
        out["original"] = history(a)
    for mode in (
        ex.OLD_OPEN,
        ex.OPEN,
        ex.DAY,
        ex.TOUCH,
        ex.LIMIT,
        ex.CHECK,
        ex.TICK,
        ex.DELAY,
        ex.DEFER_FLOOR,
    ):
        st, nv, orders = ladder.run(a, p, g, rows, start, a.days[-1], mode, True)
        f = {k: st[h] for k, h in ex.S.items()}
        f["open_through"] = int(np.sum((orders[:, 7] > 0) & (orders[:, 5] > orders[:, 4])))
        f["close_after"] = int(np.sum((orders[:, 7] > 0) & (orders[:, 5] == orders[:, 4])))
        f["days"] = len(nv)
        out[str(mode)] = f
        if save:
            dest = OUT / "comparison"
            dest.mkdir(parents=True, exist_ok=True)
            np.savez(
                dest / f"tuned2026_{start}_{mode}.npz",
                nav=nv,
                orders=orders,
                days=a.days[a.days >= start],
            )
        if mode == ex.OLD_OPEN and start == "20220101":
            assert out["original"]["n"] == f["n"] and out["original"]["w"] == f["w"]
    return out


if __name__ == "__main__":
    results = compare(tape())
    put(OUT / "incumbent_dev.json", results)
    print(pd.DataFrame(results).T["n w nav dd open_through close_after".split()].round(4).to_string())

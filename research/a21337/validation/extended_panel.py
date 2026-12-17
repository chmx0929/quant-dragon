"""Rebuild the early stress dataset with actual marks preceding 2010.

Keep the initial historical dataset intact. A verified last deal contributes
only to valuation and a new return when trading resumes. The complete
historical universe, later eligibility and OHLC arrays are never backfilled.
"""

from __future__ import annotations

import argparse
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import set_num_threads

from . import (
    aligned,
    anchor_history,
    distant_panel as dp,
    distant_risk,
    distant_test,
    sizing,
    vintage_review,
)
from .data import OUT, read, put, digest

HOME = OUT / "extended_before_2010"
FIELDS = ["valid", "eligible", "mark", "features"]


def load():
    a = aligned.earlier()
    info = read(HOME / "manifest.json")
    assert info["original"] == digest(aligned.EARLY / "manifest.json")
    assert info["prices"] == digest(anchor_history.ROOT / "sources.json")
    assert info["cache"] == digest(HOME / "panel.npz")
    with np.load(HOME / "panel.npz", allow_pickle=False) as z:
        assert np.array_equal(a.days, z["days"]) and np.array_equal(a.codes, z["codes"])
        for name in FIELDS:
            value = z[name]
            assert getattr(a, name).shape == value.shape
            setattr(a, name, value)
        a.market[["market_vol", "above20", "advance"]] = z["market"]
    return vintage_review.apply(a)


def signals(a):
    return sizing.adjust(a, distant_test.inputs(a, dp.START), sizing.method())


def rebuild():
    set_num_threads(5)
    HOME.mkdir(exist_ok=True, parents=True)
    original = aligned.earlier()
    days = original.days
    master = pd.read_csv(
        aligned.EARLY / "universe.csv",
        index_col="code",
        dtype=str,
        keep_default_na=False,
    )
    assert np.array_equal(master.index, original.codes)
    src = aligned.EARLY / "masks.npz"
    assert digest(src) == read(aligned.EARLY / "manifest.json")["risk"]
    with np.load(src, allow_pickle=False) as z:
        assert np.array_equal(z["days"], days) and np.array_equal(
            z["codes"], original.codes
        )
        block = z["cases"] | z["releases"] | z["supplemental"]
    anchors = anchor_history.load(str(days[0]))
    assert len(anchors) == 23
    with aligned.canonical():
        target, special, halted = distant_risk.population(days, master)
        quotes, market = dp.load(days, master, target)
    with patch.object(dp, "HOME", HOME):
        new, excess, usable, adj = dp.arrays(
            days, master, quotes, market, special, halted, block, anchors=anchors
        )
        dp.features(new, quotes, excess, usable, adj)
    for key, x in vars(original).items():
        if key in FIELDS:
            continue
        y = getattr(new, key)
        if key == "market":
            cols = [
                k for k in x.columns if k not in ("market_vol", "above20", "advance")
            ]
            assert x[cols].equals(y[cols])
        elif isinstance(x, np.ndarray):
            assert np.array_equal(x, y, equal_nan=x.dtype.kind == "f"), key
        else:
            assert x == y, key
    # New members with just one quote cannot have both the 5- and 20-day return.
    assert not np.any(original.valid & ~new.valid)
    plus = new.valid & ~original.valid
    assert not np.any(np.isfinite(new.features[:, :, 4][plus]))
    path = HOME / "panel.npz"
    np.savez_compressed(
        path,
        days=days,
        codes=new.codes,
        market=new.market[["market_vol", "above20", "advance"]].to_numpy(),
        **{key: getattr(new, key) for key in FIELDS},
    )
    summary = dict(
        original=digest(aligned.EARLY / "manifest.json"),
        prices=digest(anchor_history.ROOT / "sources.json"),
        cache=digest(path),
        symbols=len(anchors),
        additions=int(plus.sum()),
        eligible_changes=int((new.eligible != original.eligible).sum()),
    )
    put(HOME / "manifest.json", summary)
    print(summary, flush=True)


def compare():
    """A changed selection does not imply a changed execution. Compare both ledgers."""
    from . import baseline, settled, verified_orders

    a, s, starts, end, root, _, _ = settled.context(True, initial=True)
    b, corrected, _, _, _, _, _ = settled.context(True)
    assert starts == [dp.START]
    assert np.array_equal(a.auction, b.auction)
    for i in (1, 2, 3):
        assert np.array_equal(s[i], corrected[i])
    idx = np.flatnonzero(s[0][0, :, 0] != corrected[0][0, :, 0])

    def ticker(x):
        return str(a.codes[x]) if x >= 0 else ""

    changes = [
        dict(
            day=str(a.days[t]),
            old=ticker(s[0][0, t, 0]),
            current=ticker(corrected[0][0, t, 0]),
        )
        for t in idx
    ]
    results = {}
    for mode in ("matched", "direct_only"):

        def simulate(panel, signal):
            q = verified_orders.prices(panel, mode == "direct_only")
            return baseline.run(q, signal, dp.START, end)

        first, old = simulate(a, s)
        second, new = simulate(b, corrected)
        assert np.array_equal(first.nav, second.nav)
        assert np.array_equal(old, new, equal_nan=True)
        occupied = []
        for change in changes:
            i = a.days.searchsorted(change["day"])
            open_positions = [
                ticker(int(row[2]))
                for row in old
                if row[7] > 0 and row[1] <= i < row[10]
            ]
            assert len(open_positions) == 1
            occupied.append(open_positions[0])
        results[mode] = dict(
            days=len(first),
            orders=len(old),
            initial_nav=float(first.nav.iloc[-1]),
            final_nav=float(second.nav.iloc[-1]),
            held_at_changes=occupied,
        )
    proof = dict(changes=changes, ledgers=results, source=read(HOME / "manifest.json"))
    put(root / "anchor_effect.json", proof)
    print(proof, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--compare", action="store_true")
    if p.parse_args().compare:
        compare()
    else:
        rebuild()

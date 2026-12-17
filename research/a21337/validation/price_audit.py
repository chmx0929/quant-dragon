"""Classify declared price-band inconsistencies and check whether any reached an order.

The stamp of a restoration or a special-price interval cannot be inferred from
a standard ±10% rule. Historical anomalies are reported without backdating
a new security status or changing the frozen trading parameters.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import settled
from .data import put, digest


def inspect(early):
    a, s, starts, end, root, raw, _ = settled.context(early)
    mask = (a.open > 0) & (a.floor > 0) & (a.ceil > a.floor) & (a.ceil < 9999900)
    conflict = mask & (
        (a.low < a.floor) | (a.high > a.ceil) | (a.ceil <= a.ref) | (a.floor >= a.ref)
    )
    other = mask & (np.abs(a.ceil.astype(float) - a.ref * 1.10) > 1.01)
    i, j = np.where((conflict | other) & (a.valid | a.eligible | a.allowed))
    q = pd.DataFrame(
        dict(
            day=a.days[i],
            code=a.codes[j],
            floor=a.floor[i, j],
            ceil=a.ceil[i, j],
            ref=a.ref[i, j],
            opening=a.open[i, j],
            low=a.low[i, j],
            high=a.high[i, j],
            eligible=a.eligible[i, j],
            allowed=a.allowed[i, j],
            valid=a.valid[i, j],
            conflict=conflict[i, j],
            other=other[i, j],
            selected=(s[0][0, i, 0] == j) & s[1][0, i],
        )
    )
    q = q.loc[q.day.ge(min(starts))].copy()
    q["band"] = (100 * (q.ceil / q.ref - 1)).round().astype(int)
    target = root / "price_audit"
    target.mkdir(parents=True, exist_ok=True)
    q.to_csv(target / "flags.csv", index=False)
    inconsistent = q.loc[q.valid & q.conflict]
    days = set(inconsistent.day)
    dates = sorted(days)
    overlaps = []
    for start in starts:
        for label in ("matched", "direct_only"):
            d = root / label / (start + "_" + end)
            orders = pd.read_csv(d / "orders.csv", dtype={"signal": str, "entry": str})
            assert not orders.signal.isin(dates).any()
            ledger = pd.read_csv(
                d / "cash_proof.csv", dtype={"entry": str, "sell": str}
            )
            for kind in ("entry", "sell"):
                matched = (
                    ledger[["code", kind]]
                    .rename(columns={kind: "day"})
                    .merge(q, on=["code", "day"])
                )
                overlaps.extend(
                    matched[["day", "code", "conflict", "band"]].to_dict("records")
                )
    if overlaps:
        raise ValueError(("Audit order conflict", overlaps[:8]))
    meta = dict(
        first=min(starts),
        end=end,
        eligible_unusual=int((q.eligible & q.other).sum()),
        selected=int(q.selected.sum()),
        matched_in_ledger=len(overlaps),
        conflicts=len(inconsistent),
        dates=dates,
        exceptions=inconsistent[["day", "code"]].to_dict("records"),
        top_unusual=q.loc[q.eligible & q.other, "code"]
        .value_counts()
        .head(8)
        .to_dict(),
        sha=digest(target / "flags.csv"),
    )
    put(target / "report.json", meta)
    print(
        min(starts),
        meta["conflicts"],
        len(days),
        meta["eligible_unusual"],
        meta["selected"],
        len(overlaps),
    )


if __name__ == "__main__":
    inspect(True)
    inspect(False)

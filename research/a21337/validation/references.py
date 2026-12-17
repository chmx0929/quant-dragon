"""Check independent pre-market reference data without observing any strategy's performance."""

from __future__ import annotations
import argparse
import numpy as np
from . import auction
from .data import STORE, read, digest, put


def verify(first="20200101"):
    def get(k):
        return np.load(STORE / (k + ".npy"), mmap_mode="r")

    days, codes = get("days"), get("codes")
    ref, upper, lower = get("ref"), get("ceil"), get("floor")
    usable, op = get("valid"), get("open")
    release = read(auction.DIRECTORY / "index.json")
    assert release["codes"] == digest(STORE / "codes.npy")
    failures = np.zeros_like(usable)
    totals = {}
    examples = []
    for t in np.flatnonzero(days >= first):
        day = days[t]
        f = auction.DIRECTORY / (day + ".npz")
        assert digest(f) == release["hashes"][day], day
        with np.load(f, allow_pickle=False) as z:
            assert z["day"].item() == day
            official = z["refs"]
        close = np.column_stack((ref[t], upper[t], lower[t]))
        missing = (official <= 0).any(axis=1)
        mismatch = (official != close).any(axis=1)
        ordinary = (op[t] > 0) & (upper[t] < 9999900) & (lower[t] > 0)
        failures[t] = (missing | mismatch) & ordinary
        year = day[:4]
        m = totals.setdefault(year, dict(valid=0, conflicts=0, missing_ref=0, differ=0, dates={}))
        m["valid"] += int(usable[t].sum())
        affected = failures[t] & usable[t]
        if affected.any():
            m["conflicts"] += int(affected.sum())
            m["missing_ref"] += int(np.sum(affected & (official[:, 0] <= 0)))
            m["differ"] += int(np.sum(affected & ~missing))
            m["dates"][day] = int(affected.sum())
            j = np.flatnonzero(affected)[0]
            examples.append(
                dict(day=day, code=codes[j], before=official[j].tolist(), close=close[j].tolist())
            )
    target = STORE / "preopen.npz"
    np.savez_compressed(target, rejected=failures)
    report = dict(
        first=first,
        totals=totals,
        examples=examples[:12],
        data=digest(auction.DIRECTORY / "index.json"),
        rejected=digest(target),
        dates=digest(STORE / "days.npy"),
        codes=digest(STORE / "codes.npy"),
    )
    put(STORE / "preopen.json", report)
    print(totals, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--first", default="20180102")
    args = cli.parse_args()
    verify(args.first)

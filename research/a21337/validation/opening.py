"""Minute confirmation for every scheduled stock from the frozen incumbent rules."""

from __future__ import annotations

from collections import defaultdict
import argparse
import numpy as np

from . import baseline as b, minutes, intraday, offers
from .data import read, put, tape, END

ROOT = b.ROOT / "timing"


def needed(a, signal):
    picks = signal[0][0, :, 0]
    all_rows = defaultdict(set)
    # Include every possible order irrespective of a previous trade. No stock is chosen at the open.
    for s in np.flatnonzero(picks[:-1] >= 0):
        j = int(picks[s])
        horizon = int(signal[2][0, s, 4])
        for t in range(s + 1, min(s + horizon + 4, a.n)):
            if a.open[t, j] > 0:
                all_rows[str(a.codes[j])].add(t)
    for start in [b.START, b.OFFICIAL, b.COMMON, b.RECENT]:
        _, orders = b.run(a, signal, start)
        sample = minutes.needed(a, orders)
        for code, keys in sample.items():
            all_rows[code].update(keys)
    return all_rows


def gather(delay):
    a = offers.proxy(tape(END), earlier=True)
    signal = b.inputs(a)
    target = needed(a, signal)
    minutes.gather(a, target, ROOT, delay)
    audit = read(ROOT / "minutes.json")
    for start in [b.COMMON, b.OFFICIAL, b.RECENT, b.START]:
        df, orders = b.run(a, signal, start)
        path = b.destination(start, END)
        intraday.valuation(a, df, orders, dict(ask=b.SALE), path, audit["hashes"])
    mismatches = []
    for code, rows in target.items():
        col = a.codes.searchsorted(code)
        for t in rows:
            _, error = intraday.get(a, t, col, audit["hashes"])
            if error:
                mismatches.append((code, a.days[t], error))
    put(ROOT / "audit.json", dict(observations=audit["required"], issues=mismatches))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--delay", type=float, default=0.65)
    args = p.parse_args()
    gather(args.delay)

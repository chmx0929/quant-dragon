"""Prepare only close-of-day observation columns. Never read execution outcomes as features."""

import argparse
from time import perf_counter

import numpy as np
from engine.a21337_factors import COLUMNS, MARKET, INDEX, make_factors, market_now, market_ratio
from .data import DEV, END, OUT, STORE, tape, put, read, digest


def inputs(a, s):
    close = np.rint(a.features[s, :, 8].astype(float) * 100) / 100
    return np.stack(
        [
            a.open[s] / 100,
            a.high[s] / 100,
            a.low[s] / 100,
            a.ref[s] / 100,
            close,
            a.factor[s],
            a.features[s, :, 0],
            a.features[s, :, 7],
            a.cap[s],
            a.ceil[s] / 100,
            a.floor[s] / 100,
        ],
        axis=-1,
    )


def prepare(full=False):
    start = perf_counter()
    a = tape(END if full else DEV)
    target = OUT / ("later" if full else "early")
    target.mkdir(exist_ok=True, parents=True)
    offset = int(a.days.searchsorted(DEV, "right")) if full else 60
    shape = (a.n - offset, len(a.codes), len(COLUMNS))
    fp = target / "factors.npy"
    values = np.lib.format.open_memmap(fp, mode="w+", dtype="f4", shape=shape)
    market = np.zeros((a.n - offset, len(MARKET)))
    for i0 in range(offset, a.n, 80):
        s = slice(i0 - 60, min(a.n, i0 + 80))
        bars = inputs(a, s)
        for t in range(i0, s.stop):
            i = t - i0
            x = make_factors(bars[i : i + 61], a.valid[t], a.features[t])
            values[t - offset] = x
            market[t - offset] = market_now(x, a.valid[t])
            assert np.isfinite(x[a.eligible[t], INDEX["cap"]]).mean() > 0.99
        if (i0 - offset) % 240 == 0:
            print(str(a.days[i0]), round(perf_counter() - start, 1), flush=True)
    values.flush()
    np.save(target / "market.npy", market)
    put(
        target / "manifest.json",
        dict(
            columns=COLUMNS,
            market=MARKET,
            first=str(a.days[offset]),
            end=str(a.days[-1]),
            shape=shape,
            input=digest(STORE / "index.json"),
            fingerprint=digest(fp),
        ),
    )
    print(target.name, shape, round(perf_counter() - start, 1))


def get(a, lo=60, hi=None):
    hi = a.n if hi is None else hi
    assert 60 <= lo < hi <= a.n
    split = a.days.searchsorted(DEV, "right")
    parts = []
    for name, start, stop in (("early", 60, split), ("later", split, a.n)):
        left, right = max(start, lo), min(stop, hi)
        if left < right:
            d = OUT / name
            index = read(d / "manifest.json")
            assert index["columns"] == COLUMNS and index["first"] == a.days[start]
            parts.append(np.load(d / "factors.npy", mmap_mode="r")[left - start : right - start])
    return parts[0] if len(parts) == 1 else np.concatenate(parts)


def daily(a):
    split = a.days.searchsorted(DEV, "right")
    x = np.full((a.n, len(MARKET)), np.nan)
    x[60:split] = np.load(OUT / "early/market.npy", mmap_mode="r")[: split - 60]
    if a.n > split:
        x[split:] = np.load(OUT / "later/market.npy", mmap_mode="r")[: a.n - split]
    return market_ratio(x)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--full", action="store_true")
    prepare(cli.parse_args().full)

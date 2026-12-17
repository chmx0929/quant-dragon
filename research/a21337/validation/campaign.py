"""Parameter sweeps on the development period only, with a persistent compact summary grid."""

from __future__ import annotations

import argparse
from itertools import product
import time
import numpy as np

from . import execution as ex, factors, rules
from .data import DEV, OUT, put, read, tape, digest

SLOTS = (1, 3, 6, 10)
CAPS = (-400, -250, -150, -75, 0, 100, 250, 500)
EXITS = (
    (1, 0, 0, 0),
    (2, 0, 0, 0),
    (3, 0, 0, 0),
    (5, 0, 0, 0),
    (8, 0, 0, 0),
    (3, 3, 0, 0),
    (5, 4, 0, 0),
    (8, 5, 0, 0),
    (5, 0, 5, 4),
    (8, 4, 8, 5),
)
FIELDS = "score ann dd n w best worst active sent orders fills duration y0 y1 y2 y3 d0 d1 d2 d3 n0 n1 n2 n3".split()
F = {k: i for i, k in enumerate(FIELDS)}


def merit(st):
    """Mean log return, shrunk win rate, equity drawdown, worst year & sample size."""
    n, w, dd = st[:, 0], st[:, 1], st[:, 6]
    annual = st[:, ex.NS :: ex.NY]
    trades = st[:, ex.NS + 2 :: ex.NY]
    active = st[:, ex.NS + 4 :: ex.NY]
    assert annual.shape[1] == trades.shape[1]
    wins = (w - 0.5 * n) / (80 + n)
    risk = 1.15 * dd + 0.20 * annual.std(axis=1) + 0.5 * np.maximum(0, dd - 0.3)
    size = np.minimum(1, np.sqrt(n / 110))
    score = (annual.mean(axis=1) + 2.0 * wins) * size - risk + 0.25 * annual.min(axis=1)
    score -= 0.15 * np.maximum(0, 1 - trades.min(axis=1) / 10) + 0.10 * np.maximum(
        0, 1 - active.sum(axis=1) / 70
    )
    score -= 0.1 * np.maximum(0, 1 - n / 100)
    score[n < 25] = -5
    return score


def pack(st):
    out = np.column_stack(
        [
            merit(st),
            st[:, ex.NS :: ex.NY].mean(axis=1),
            st[:, 6],
            st[:, :2],
            st[:, 10:12],
            st[:, ex.NS + 4 :: ex.NY].sum(axis=1),
            st[:, 2:5],
            st[:, 12],
            st[:, ex.NS :: ex.NY],
            st[:, ex.NS + 1 :: ex.NY],
            st[:, ex.NS + 2 :: ex.NY],
        ]
    )
    assert out.shape[1] == len(FIELDS)
    return out.astype(np.float32)


def inputs(a, name):
    specs = read(OUT / (name + ".json"))
    p = np.load(OUT / (name + ".npy"), mmap_mode="r")
    assert len(specs) == len(p)
    gn, g = rules.gates(factors.daily(a))
    return specs, p, gn, g


def matrix(nr, ng):
    rows = [[0, j, k, c, *e, ex.DAY] for j, k, c, e in product(range(ng), SLOTS, CAPS, EXITS)]
    m = np.tile(np.asarray(rows, dtype=np.int32), (nr, 1))
    m[:, 0] = np.repeat(np.arange(nr), len(rows))
    return m


def run(name, batch=8):
    a = tape()
    specs, p, gn, g = inputs(a, name)
    dest = OUT / "campaign" / name
    dest.mkdir(exist_ok=True, parents=True)
    start = time.perf_counter()
    shape = (len(specs), len(gn), len(SLOTS), len(CAPS), len(EXITS), len(FIELDS))
    info = dict(
        rank=specs,
        gate=gn,
        slots=SLOTS,
        caps=CAPS,
        exits=EXITS,
        fields=FIELDS,
        shape=shape,
        ranks=digest(OUT / (name + ".npy")),
        end=str(a.days[-1]),
        sizing=ex.SIZING,
    )
    print(name, shape, np.prod(shape[:-1]), flush=True)
    fp = dest / "grid.npy"
    summary = np.lib.format.open_memmap(fp, mode="w+", dtype=np.float32, shape=shape)
    block = matrix(batch, len(gn))
    top = -99.0
    for r in range(0, len(p), batch):
        e = min(r + batch, len(p))
        params = block if e - r == batch else matrix(e - r, len(gn))
        st = ex.simulate(a, p[r:e], g, params)
        data = pack(st)
        top = max(top, float(data[:, 0].max()))
        summary[r:e] = data.reshape((e - r, *shape[1:]))
        if r % (batch * 8) == 0 or e == len(p):
            print(
                "rows",
                e,
                "elapsed",
                round(time.perf_counter() - start, 2),
                "highest",
                round(top, 4),
                flush=True,
            )
    summary.flush()
    put(
        dest / "manifest.json",
        dict(
            **info,
            seconds=round(time.perf_counter() - start, 2),
            file=digest(fp),
            engine=digest(ex.__file__),
        ),
    )
    print("finished", name, round(time.perf_counter() - start, 2), flush=True)


def load(name):
    dest = OUT / "campaign" / name
    info = read(dest / "manifest.json")
    assert info["fields"] == FIELDS and info["end"] <= DEV and info["sizing"] == ex.SIZING
    grid = np.load(dest / "grid.npy", mmap_mode="r")
    assert list(grid.shape) == info["shape"]
    return info, grid


def spec(info, z):
    i, j, k, c, h = z
    return dict(
        rank=info["rank"][i],
        gate=info["gate"][j],
        slots=info["slots"][k],
        cap=info["caps"][c],
        exit=info["exits"][h],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    run(args.name)
    if args.report:
        from .stability import report

        report(args.name)

"""Check whether staggering entries improves drawdown and reduces path dependence."""

import argparse
from time import perf_counter
from itertools import product

import numpy as np
import pandas as pd

from . import campaign as cp, ladder, stability
from .data import OUT, tape, put, digest


GATES = (
    "all",
    "steady",
    "safe",
    "small",
    "broad",
    "leaders",
    "new_high",
    "healthy",
    "follow",
    "rotate",
    "tiny",
    "drawdown",
    "bounce",
    "soft",
    "warm",
    "small_trend",
    "strong",
)
SLOTS = (1, 3, 6)
CAPS = (-200, -75, 0, 100, 250)
EXITS = ((1, 0, 0, 0), (2, 0, 0, 0), (3, 0, 0, 0), (5, 0, 0, 0), (5, 4, 0, 0), (8, 4, 8, 5))


def space(gn, size):
    rows = np.array(
        [
            [i, gn.index(key), k, c, *e, e[0] + 1, 10000]
            for i, key, k, c, e in product(range(size), GATES, SLOTS, CAPS, EXITS)
        ],
        np.int32,
    )
    return rows


def robustness(f):
    z = np.clip(f[..., 0], -0.6, 1.0)
    first = stability.smooth(z, 2, stability.weights(len(SLOTS)))
    second = stability.smooth(first, 3, stability.weights(len(CAPS)))
    avg = 0.50 * second + 0.50 * second.mean(axis=4, keepdims=True)
    prior = 0.12 * z + 0.18 * first + 0.70 * avg - 0.35 * np.maximum(0.0, z - avg - 0.07)
    bad = (
        (f[..., 4] < 40)
        | (f[..., 2] > 0.33)
        | (f[..., 1] < 0.025)
        | (f[..., 3] < 90)
        | (f[..., 20:24].min(axis=-1) < 6)
    )
    prior[bad] = -9.0
    return prior


def run(name, batch=16):
    a = tape()
    specs, p, gn, g = cp.inputs(a, name)
    dest = OUT / "campaign" / name
    dest.mkdir(parents=True, exist_ok=True)
    clock = perf_counter()
    rows = space(gn, batch)
    shape = (len(specs), len(GATES), len(SLOTS), len(CAPS), len(EXITS), len(cp.FIELDS))
    total = int(np.prod(shape[:-1]))
    print(name, total, flush=True)
    selected = []
    for i in range(0, len(specs), batch):
        count = min(batch, len(specs) - i)
        params = rows[: count * len(rows) // batch]
        st = ladder.run(a, p[i : i + count], g, params)
        data = cp.pack(st).reshape((count, *shape[1:]))
        score = robustness(data)
        for v in range(count):
            for j, gate in enumerate(GATES):
                z = score[v, j]
                idx = np.unravel_index(z.argmax(), z.shape)
                if z[idx] < -0.5:
                    continue
                key = (v, j, *idx)
                k, c, h = idx
                row = dict(
                    family=name,
                    i=i + v,
                    mask=specs[i + v][0],
                    signal=specs[i + v][1],
                    gate=gate,
                    slots=SLOTS[k],
                    bid=CAPS[c],
                    sell="/".join(map(str, EXITS[h])),
                    slices=EXITS[h][0] + 1,
                    robust=z[idx],
                )
                row.update(zip(cp.FIELDS, data[key]))
                selected.append(row)
        if i % (batch * 8) == 0:
            print(i, len(selected), round(perf_counter() - clock, 2), flush=True)
    table = pd.DataFrame(selected).sort_values("robust", ascending=False, kind="stable")
    table["wr"] = table.w / table.n
    table["capital"] = np.expm1(table.ann.astype(float) * 4)
    table.to_csv(dest / "stagger.csv", index=False, float_format="%.8g")
    put(
        dest / "stagger.json",
        dict(
            ranks=digest(OUT / (name + ".npy")),
            size=total,
            slots=SLOTS,
            bids=CAPS,
            exits=EXITS,
            gates=GATES,
            engine=digest(ladder.__file__),
        ),
    )
    print("finished", name, len(table), round(perf_counter() - clock, 2), flush=True)
    print(
        table.drop_duplicates(["mask", "signal"])
        .head(8)["mask signal gate slots bid sell robust score capital dd n wr y0 y1 y2 y3".split()]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("names", nargs="+")
    for n in cli.parse_args().names:
        run(n)

"""Signal-date choice between two rankings. No future price or calendar regime labels."""

from __future__ import annotations

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd

from . import campaign as cp, execution as ex, factors, ladder, offers, rules
from .data import OUT, tape, put, read

FAMILIES = ("rules", "trees", "neural", "price", "cashflow")
ROUTING = ("broad", "wide", "safe", "small", "stress", "healthy", "rotate", "leaders", "warm")
ASKS = ((0, 0, 0, 0), (1, -100, 1, 0), (1, 50, 1, 0), (2, 100, 1, 0), (2, 200, 2, 0))
SLOTS = (1, 3)
BIDS = (-175, -100, -50, 0)


def signal_pool(names):
    selected = []
    for name in names:
        scores = pd.read_parquet(OUT / "campaign" / name / "offers.parquet")
        scores = scores[(scores["mask"] != "base") & (scores.sent >= 80) & (scores.n >= 120)]
        specs = read(OUT / (name + ".json"))
        shortlist = []
        # Include profitable, conservative and non-micro representatives in each family.
        for by, mask, number in [
            ("mix", True, 3),
            ("checked_ann", True, 1),
            ("mix", scores["mask"].isin(["mid", "other", "major", "liquid", "resilient"]), 2),
        ]:
            table = scores if mask is True else scores[mask]
            shortlist += (
                table.sort_values(by, ascending=False, kind="stable")
                .drop_duplicates("signal")
                .i.head(number)
                .tolist()
            )
        for i in sorted(set(shortlist)):
            selected.append((name, int(i), *specs[i]))
    return selected


def join(p1, p2, gate, kind):
    if kind == "route":
        return np.where(gate[:, None], p1, p2)
    if kind == "joint":
        # Slot one belongs to the first ranker. Slot two to the second, slot three to the next distinct.
        pairs = np.stack((p1[:, :3], p2[:, :3]), axis=-1).reshape(len(p1), -1)
        out = np.full((len(p1), 3), -1, np.int16)
        for i, row in enumerate(pairs):
            ids = list(dict.fromkeys(int(j) for j in row if j >= 0))[:3]
            out[i, : len(ids)] = ids
        return out
    raise ValueError(kind)


def grid(a, sources, gn, g, name):
    paths = []
    configs = []
    for i in range(len(sources)):
        for j in range(len(sources)):
            if i == j:
                continue
            collate = ROUTING + (("joint",) if i < j else ())
            for key in collate:
                is_joint = key == "joint"
                gate = g[gn.index("all" if is_joint else key)]
                paths.append(join(sources[i], sources[j], gate, "joint" if is_joint else "route"))
                configs.append((i, j, key))
    return configs, np.asarray(paths, dtype=np.int16)


def sweep(a, p, gn, g, configs, batch=160):
    tic = perf_counter()
    block = np.array(list(product(range(batch), SLOTS, BIDS, (0, 2), range(len(ASKS)))), dtype=np.int32)
    rows = np.zeros((len(block), 10), np.int32)
    rows[:, 0] = block[:, 0]
    rows[:, 1] = gn.index("all")
    rows[:, 2:4] = block[:, 1:3]
    rows[:, 4] = 1
    rows[:, 8] = block[:, 3]
    rows[:, 9] = 10000
    asks = np.asarray(ASKS, dtype=np.int32)[block[:, -1]]
    data = []
    simulations = 0
    for first in range(0, len(p), batch):
        segment = p[first : first + batch]
        n = len(segment)
        m = n * len(block) // batch
        valid = block[:m]
        main = ladder.run(a, segment, g, rows[:m], exits=asks[:m])
        adverse = ladder.run(a, segment, g, rows[:m], mode=ex.CHECK, exits=asks[:m])
        tick = ladder.run(a, segment, g, rows[:m], mode=ex.TICK, exits=asks[:m])
        late = ladder.run(a, segment, g, rows[:m], mode=ex.DELAY, exits=asks[:m])
        simulations += m
        score = (
            0.50 * cp.merit(main)
            + 0.23 * cp.merit(adverse)
            + 0.15 * cp.merit(tick)
            + 0.12 * cp.merit(late)
        )
        measure = score.reshape(n, len(SLOTS), len(BIDS), 2, len(ASKS))
        by_ask = measure.mean(axis=-1, keepdims=True)
        by_bid = measure.mean(axis=2, keepdims=True)
        by_slots = by_bid.mean(axis=1, keepdims=True)
        robust = (0.25 * measure + 0.30 * by_ask + 0.25 * by_bid + 0.20 * by_slots).reshape(n, -1)
        status = cp.pack(main)
        for j in range(n):
            left, right, key = configs[j + first]
            if key == "joint":
                robust[j, : robust.shape[1] // 2] = -9
            for loc in np.argsort(-robust[j], kind="stable")[:3]:
                ix = j * robust.shape[1] + loc
                _, k, c, s, h = map(int, valid[ix])
                z = dict(
                    i=first + j,
                    left=left,
                    right=right,
                    switch=key,
                    slots=k,
                    bid=c,
                    slices=s,
                    ask="/".join(map(str, ASKS[h])),
                    sell="1/0/0/0",
                    gate="all",
                    family="routing",
                    robust=robust[j, loc],
                )
                z.update(zip(cp.FIELDS, status[ix]))
                for label, st in (("checked", adverse), ("tick", tick), ("later", late)):
                    z[label + "_ann"] = st[ix, ex.NS :: ex.NY].mean()
                    z[label + "_dd"] = st[ix, 6]
                data.append(z)
        if first % (batch * 5) == 0:
            print(first, simulations, round(perf_counter() - tic, 1), flush=True)
    df = pd.DataFrame(data).sort_values("robust", ascending=False, kind="stable")
    df["wr"] = df.w / np.maximum(1, df.n)
    return df, simulations


def run(names=FAMILIES):
    a = offers.proxy(tape())
    gn, g = rules.gates(factors.daily(a))
    specs = signal_pool(names)
    sources = [np.load(OUT / (name + ".npy"), mmap_mode="r")[i, :, :3] for name, i, _, _ in specs]
    configs, p = grid(a, sources, gn, g, specs)
    print(len(specs), len(configs), flush=True)
    df, count = sweep(a, p, gn, g, configs)
    dest = OUT / "campaign/routing"
    dest.mkdir(exist_ok=True, parents=True)
    put(dest / "index.json", dict(specs=specs, pairs=configs, count=count))
    df.to_parquet(dest / "review.parquet", index=False)
    print(
        df.drop_duplicates(["left", "right"])
        .head(7)["left right switch slots bid slices ask robust ann dd n wr checked_ann".split()]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*")
    run(parser.parse_args().names or FAMILIES)

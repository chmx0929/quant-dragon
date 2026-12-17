"""Compare precommitted exits and conservative treatment of unsupported opening prints."""

from __future__ import annotations

import argparse
from copy import copy
from time import perf_counter

import numpy as np
import pandas as pd

from . import auction, campaign as cp, execution as ex, ladder, scrutiny
from .data import OUT, tape, put, digest

OFFERS = [(0, 0, 0, 0)]
for kind in (1, 2):
    levels = (
        (-450, -300, -200, -125, -75, -35, 0, 35, 75, 125, 200, 300)
        if kind == 1
        else (-200, -100, -50, 0, 50, 100, 150, 200, 300, 450, 600)
    )
    for offset in levels:
        OFFERS.extend((kind, offset, n, step) for n, step in ((1, 0), (2, 0), (3, 75)))
COUNT = len(OFFERS)


def proxy(a, *, earlier=False):
    b = copy(a)
    b.auction_start = "20180102" if earlier else "20200102"
    cache = OUT / ("early/auction_prior.npy" if earlier else "early/auction_proxy.npy")
    stop = int(a.days.searchsorted("20220101"))
    lo = int(a.days.searchsorted(b.auction_start))
    if not cache.exists():
        result = np.zeros((stop - lo, len(a.codes)), bool)
        for i, t in enumerate(range(lo, stop)):
            with np.load(auction.DIRECTORY / (a.days[t] + ".npz")) as z:
                assert z["day"].item() == a.days[t]
                p = z["proxy"]
                result[i] = (p[:, 0] == a.open[t]) & (p[:, 0] > 0)
        np.save(cache, result)
    b.auction = a.auction.copy()
    b.auction[lo:stop] = np.load(cache)
    return b


def audit_vectors(a, ledger):
    fills = ledger[ledger[:, 7] > 0]
    if not len(fills):
        return {}
    t, j, exits = [fills[:, i].astype(int) for i in (1, 2, 10)]
    done = exits > 0
    buy = a.open[t, j] < fills[:, 4]
    confirmed = a.auction[t, j]
    missing = buy & ~confirmed
    ref = exits[done]
    sec = j[done]
    supported = a.auction[ref, sec]
    return dict(
        n=len(fills),
        opening_buy=int(buy.sum()),
        unconfirmed_open_buy=int(missing.sum()),
        sold=len(ref),
        no_open_print_on_sale_day=int((~supported).sum()),
        delayed=int(np.sum(ref > fills[done, 8] + 1)),
    )


def weights():
    w = np.zeros((COUNT, COUNT))
    w[0, 0] = 1
    for i, (kind, limit, wait, step) in enumerate(OFFERS[1:], 1):
        for j, (k0, l0, w0, _) in enumerate(OFFERS[1:], 1):
            if k0 == kind and w0 == wait and abs(l0 - limit) <= 150:
                w[i, j] = np.exp(-abs(l0 - limit) / 130.0)
    return w / w.sum(axis=1, keepdims=True)


def candidates(name):
    dest = OUT / "campaign" / name
    table = pd.read_csv(dest / "review.csv")
    v = table[(table.n >= 105) & (table.sent >= 70) & (table["mask"] != "base")].copy()
    kept = []
    for criterion in ("review", "robust", "ann", "tick_ann", "miss_ann"):
        selected = v.sort_values(criterion, ascending=False, kind="stable")
        kept.extend([selected.head(100), selected.drop_duplicates(["mask", "signal"]).head(100)])
    return (
        pd.concat(kept)
        .drop_duplicates("family i gate slots bid sell slices".split())
        .reset_index(drop=True)
    )


def save_column(data, s, prefix):
    data[prefix + "_ann"] = s[:, ex.NS :: ex.NY].mean(axis=1)
    data[prefix + "_dd"] = s[:, 6]
    data[prefix + "_wr"] = s[:, 1] / np.maximum(s[:, 0], 1)


def run(name):
    t0 = perf_counter()
    a = proxy(tape())
    specs, p, gn, g = cp.inputs(a, name)
    c = candidates(name)
    rows = scrutiny.configs(c, gn)
    offers = np.tile(np.asarray(OFFERS, np.int32), (len(rows), 1))
    orders = np.repeat(rows, COUNT, axis=0)
    print("orders", name, len(c), len(orders), flush=True)
    normal = ladder.run(a, p, g, orders, exits=offers)
    assert np.allclose(normal[::COUNT, 0], c.n) and np.allclose(normal[::COUNT, 6], c.dd, atol=1.0e-6)
    checked = ladder.run(a, p, g, orders, mode=ex.CHECK, exits=offers)
    tick = ladder.run(a, p, g, orders, mode=ex.TICK, exits=offers)
    later = ladder.run(a, p, g, orders, mode=ex.DELAY, exits=offers)
    touch = ladder.run(a, p, g, orders, mode=ex.TOUCH, exits=offers)
    performance = (
        0.44 * cp.merit(normal)
        + 0.24 * cp.merit(checked)
        + 0.12 * cp.merit(tick)
        + 0.10 * cp.merit(later)
        + 0.10 * cp.merit(touch)
    )
    adjacent = (performance.reshape(len(rows), COUNT) @ weights().T).ravel()
    v = c.loc[c.index.repeat(COUNT)].reset_index(drop=True).copy()
    v["ask_id"] = np.tile(np.arange(COUNT), len(c))
    v["ask"] = ["/".join(map(str, OFFERS[i])) for i in v.ask_id]
    v["offer_score"] = 0.35 * performance + 0.65 * adjacent
    v["mix"] = v.offer_score + 0.40 * v.review + 0.15 * v.robust
    v["base_ann"] = v.ann
    v["base_dd"] = v.dd
    v["base_wr"] = v.wr
    for key in (
        "miss_ann",
        "miss_dd",
        "reset_low",
        "reset_avg",
        "reset_up",
        "late_dd",
        "late_start",
        "exposure",
        "miss_wr",
        "worst_year",
        "avg_hold",
        "fill_rate",
        "gross_pct",
        "capital",
        "floor_ann",
        "open_ann",
        "floor_dd",
        "open_dd",
        "floor_wr",
        "open_wr",
        "limit_ann",
        "limit_dd",
        "limit_wr",
    ):
        if key in v:
            del v[key]
    for k, z in zip(cp.FIELDS, cp.pack(normal).T):
        v[k] = z
    v["wr"] = v.w / np.maximum(1, v.n)
    v["exposure"] = normal[:, 7] / (a.n - int(a.days.searchsorted("20200101")))
    for key, st in (("checked", checked), ("tick", tick), ("later", later), ("touch", touch)):
        save_column(v, st, key)
    v.sort_values("mix", ascending=False, kind="stable", inplace=True)
    dest = OUT / "campaign" / name
    v.to_parquet(dest / "offers.parquet", compression="zstd", index=False)
    put(
        dest / "offers.json",
        dict(orders=len(orders), choices=len(rows), offers=OFFERS, source=digest(ladder.__file__)),
    )
    print(name, round(perf_counter() - t0, 1), flush=True)
    print(
        v.drop_duplicates(["mask", "signal"])
        .head(9)[
            "mask signal gate slots bid sell slices ask mix ann dd n wr checked_ann checked_dd later_ann tick_ann".split()
        ]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("names", nargs="+")
    for key in cli.parse_args().names:
        run(key)

"""One common comparison of fixed, learned and switching policies using only 2020-2023."""

from __future__ import annotations

import argparse
from time import perf_counter
import numpy as np
import pandas as pd

from . import campaign as cp, execution as ex, ladder, offers, routing, rules, factors
from .data import OUT, tape, DEV, put, read

ROOT = OUT / "review"


def spec(name, index, raw):
    mask, signal = raw[index]
    return dict(family=name, mask=mask, signal=signal)


def identify(row, raw, route=None):
    if row.family == "routing":
        i, j, gate = route["pairs"][row.i]
        items = []
        for k in (i, j):
            family, _, mask, signal = route["specs"][k]
            items.append(dict(family=family, mask=mask, signal=signal))
        value = dict(switch=gate, signals=items)
    else:
        value = dict(switch="single", signals=[spec(row.family, row.i, raw[row.family])])
    return dict(
        **value,
        gate=row.gate,
        slots=int(row.slots),
        cap=int(row.bid),
        hold=list(map(int, row.sell.split("/"))),
        slices=int(row.slices),
        ask=list(map(int, row.ask.split("/"))),
        fraction=10000,
    )


def parameters(record, i, j):
    return [i, j, record["slots"], record["cap"], *record["hold"], record["slices"], record["fraction"]]


def subselect(v, limit):
    v = v[
        (v.n >= 100)
        & (v.sent >= 68)
        & (v.dd < 0.34)
        & (v.ann > 0.1)
        & (v.checked_ann > -0.05)
        & (v.tick_ann > 0.02)
        & (v.later_ann > -0.12)
    ].copy()
    v["safety"] = (
        0.45 * v.ann
        + 0.35 * v.checked_ann
        + 0.20 * v.tick_ann
        + 0.8 * (v.wr - 0.5)
        - 0.65 * (v.dd + v.checked_dd)
    )
    chosen = []
    for col in (("mix" if "mix" in v else "robust"), "safety", "robust"):
        t = v.sort_values(col, ascending=False, kind="stable")
        chosen.extend([t.head(limit // 3), t.drop_duplicates(["i", "slices"]).head(limit // 2)])
    return (
        pd.concat(chosen)
        .drop_duplicates("i gate slots bid slices sell ask".split())
        .reset_index(drop=True)
    )


def policies(names):
    raw = {n: read(OUT / (n + ".json")) for n in names if n != "routing"}
    picked = []
    for name in names:
        route = None
        folder = OUT / "campaign" / name
        if name == "routing":
            route = read(folder / "index.json")
            df = pd.read_parquet(folder / "review.parquet")
        else:
            df = pd.read_parquet(folder / "offers.parquet")
        q = subselect(df, 200)
        picked.extend(identify(row, raw, route) for row in q.itertuples())
    return picked


def assemble(a, items):
    # Store only the necessary ranked securities, in a deterministic order.
    families = sorted({s["family"] for p in items for s in p["signals"]})
    sources = {k: np.load(OUT / (k + ".npy"), mmap_mode="r") for k in families}
    specs = {k: read(OUT / (k + ".json")) for k in families}
    gn, g = rules.gates(factors.daily(a))
    ranks = []
    index = {}
    rows = []
    for p in items:
        key = (p["switch"], tuple((s["family"], s["mask"], s["signal"]) for s in p["signals"]))
        if key not in index:
            index[key] = len(ranks)
            values = [sources[k][specs[k].index([m, v])] for k, m, v in key[1]]
            x = values[0]
            if key[0] == "joint":
                z = routing.join(x, values[1], None, "joint")
                x = np.full_like(x, -1)
                x[:, :3] = z
            elif key[0] != "single":
                x = routing.join(x, values[1], g[gn.index(key[0])], "route")
            ranks.append(x)
        rows.append(parameters(p, index[key], gn.index(p["gate"])))
    return (
        np.asarray(ranks),
        g,
        np.asarray(rows, np.int32),
        np.array([p["ask"] for p in items], np.int32),
    )


def evaluate(a, p, g, rows, asks):
    def sim(config=rows, gate=g, exit_spec=asks, mode=ex.DAY, start="20200101", stop=DEV):
        return ladder.run(a, p, gate, config, start, stop, mode, False, exit_spec)

    base = sim()
    u = pd.DataFrame(cp.pack(base), columns=cp.FIELDS)
    u["exposure"] = base[:, 7] / (a.n - int(a.days.searchsorted("20200101")))
    u["wr"] = u.w / np.maximum(1, u.n)
    u["avg_hold"] = u.duration / np.maximum(1, u.n)

    def metrics(tag, st):
        u[tag + "_ann"] = st[:, ex.NS :: ex.NY].mean(axis=1)
        u[tag + "_dd"] = st[:, 6]
        u[tag + "_wr"] = st[:, 1] / np.maximum(1.0, st[:, 0])

    for label, mode in [
        ("proxy", ex.CHECK),
        ("tick", ex.TICK),
        ("touch", ex.TOUCH),
        ("later", ex.DELAY),
        ("limit", ex.LIMIT),
        ("floor", ex.DEFER_FLOOR),
    ]:
        metrics(label, sim(mode=mode))
    shifted = []
    offset = int(a.days.searchsorted("20200101"))
    for k in (1, 2, 3, 4, 5, 8, 10, 15, 20, 30, 40):
        shifted.append(sim(start=a.days[offset + k]))

    def adverse(tag, st):
        d = np.stack(st)
        u[tag + "_ann"] = np.quantile(d[:, :, ex.NS :: ex.NY].mean(axis=2), 0.20, axis=0)
        u[tag + "_dd"] = np.quantile(d[:, :, 6], 0.80, axis=0)
        u[tag + "_wr"] = np.quantile(d[:, :, 1] / np.maximum(1, d[:, :, 0]), 0.20, axis=0)

    adverse("start", shifted)
    rng = np.random.default_rng(20261217)
    omitted = [sim(gate=g & (rng.random(a.n) > 0.1)[None]) for _ in range(24)]
    adverse("miss", omitted)
    neighbors = []
    for size in (-1, 1):
        v = rows.copy()
        v[:, 3] += size * 35
        neighbors.append(sim(v))
        q = asks.copy()
        q[:, 1] += size * 40
        neighbors.append(sim(exit_spec=q))
        v = rows.copy()
        v[:, 2] = np.clip(v[:, 2] + size, 1, p.shape[2])
        neighbors.append(sim(v))
    adverse("near", neighbors)
    yearly = np.stack([sim(start=str(y) + "0101", stop=str(y) + "1231") for y in range(2020, 2024)])
    u["new_min"] = yearly[:, :, ex.NS].min(axis=0)
    u["new_mean"] = yearly[:, :, ex.NS].mean(axis=0)
    u["minyear"] = base[:, ex.NS :: ex.NY].min(axis=1)
    u["first"] = base[:, ex.NS : ex.NS + 2 * ex.NY : ex.NY].mean(axis=1)
    u["last"] = base[:, ex.NS + 2 * ex.NY :: ex.NY].mean(axis=1)
    return u


def assess(u):
    # The formation period is not a test set. Reward reproducible annual returns,
    # shrunk hit rate, peak-to-trough risk and the adverse fifth of execution variations.
    avg = (
        0.22 * u.ann
        + 0.17 * u.proxy_ann
        + 0.12 * u.tick_ann
        + 0.17 * u.miss_ann
        + 0.12 * u.near_ann
        + 0.10 * u.later_ann
        + 0.10 * u.start_ann
    )
    risk = (
        0.26 * u.dd
        + 0.18 * u.proxy_dd
        + 0.15 * u.miss_dd
        + 0.15 * u.near_dd
        + 0.14 * u.later_dd
        + 0.12 * u.start_dd
    )
    prob = (u.w - 0.5 * u.n) / (u.n + 80)
    wins = (
        0.35 * prob
        + 0.20 * (u.proxy_wr - 0.5)
        + 0.15 * (u.near_wr - 0.5)
        + 0.15 * (u.miss_wr - 0.5)
        + 0.15 * (u.tick_wr - 0.5)
    )
    years = 0.5 * np.minimum(u["first"], u["last"]) + 0.25 * u.new_min + 0.25 * u.minyear
    reward = 0.80 * avg + 0.30 * years + 1.65 * wins - 1.38 * risk
    reward -= 0.4 * np.maximum(0.0, u.dd - 0.2) + 0.2 * np.maximum(0.0, u.ann - u.near_ann - 0.10)
    reward -= 0.4 * np.maximum(0.0, u.ann - u.miss_ann - 0.15)
    reward -= 0.12 * np.maximum(0.0, 1 - u.sent / 140)
    return reward


def run(names):
    tic = perf_counter()
    records = policies(names)
    print("shortlist", len(records), flush=True)
    a = offers.proxy(tape())
    p, g, rows, asks = assemble(a, records)
    v = evaluate(a, p, g, rows, asks)
    v["id"] = np.arange(len(v))
    v["family"] = [p["signals"][0]["family"] if p["switch"] == "single" else "routing" for p in records]
    v["mask"] = [p["signals"][0]["mask"] for p in records]
    v["signal"] = [p["signals"][0]["signal"] for p in records]
    v["switch"] = [p["switch"] for p in records]
    v["gate"] = [p["gate"] for p in records]
    v["entry"] = ["/".join(map(str, (p["slots"], p["cap"], p["hold"][0], p["slices"]))) for p in records]
    v["ask"] = ["/".join(map(str, p["ask"])) for p in records]
    v["selection"] = assess(v) - 0.04 * (v.family == "routing")
    v.sort_values("selection", ascending=False, kind="stable", inplace=True)
    ROOT.mkdir(exist_ok=True, parents=True)
    put(ROOT / "policies.json", records)
    v.to_csv(ROOT / "shortlist.csv", index=False, float_format="%.9g")
    print(round(perf_counter() - tic, 1), flush=True)
    print(
        v.drop_duplicates(["family", "mask", "signal"])
        .head(15)[
            "id family mask signal switch gate entry ask selection ann dd wr n proxy_ann later_ann miss_ann minyear".split()
        ]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("names", nargs="*")
    run(cli.parse_args().names or [*routing.FAMILIES, "routing"])

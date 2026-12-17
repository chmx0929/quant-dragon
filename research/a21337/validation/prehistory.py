"""Short history stress and selection stability, before opening 2024 onwards."""

from __future__ import annotations

import argparse
from time import perf_counter
import numpy as np
import pandas as pd

from . import blend, offers, execution as ex, factors, focus, ladder, lock, routing, rules, shortlist
from .data import OUT, DEV, read, tape, put, digest

DIR = OUT / "prior"
START = "20180101"
STOP = "20191231"


def prepare(kind):
    a = tape(STOP)
    spec = read(OUT / (kind + ".json"))
    mod = {"rules": rules, "trees": blend, "neural": blend, "price": focus, "cashflow": focus}[kind]
    args = (a,) if mod is rules else (a, kind)
    cfg, p = mod.build(*args, start=2018, stop=2019)
    assert list(map(list, cfg)) == spec and p.shape[1] == a.n
    DIR.mkdir(exist_ok=True, parents=True)
    file = DIR / (kind + ".npy")
    np.save(file, p)
    put(
        DIR / (kind + ".json"),
        dict(first=START, end=STOP, sha256=digest(file), values=digest(OUT / (kind + ".json"))),
    )


def previous(a, items, gn, g):
    n = {s["family"] for p in items for s in p["signals"]}
    specs = {k: read(OUT / (k + ".json")) for k in n}
    sources = {k: np.load(DIR / (k + ".npy"), mmap_mode="r") for k in n}
    first = a.days.searchsorted("20200101")
    ranks = []
    keys = {}
    for policy in items:
        key = (policy["switch"], tuple((v["family"], v["mask"], v["signal"]) for v in policy["signals"]))
        if key in keys:
            continue
        keys[key] = len(keys)
        p = [sources[k][specs[k].index([m, s])] for k, m, s in key[1]]
        ranks.append(lock.combine(p, policy, gn, g[:, :first]))
    return np.asarray(ranks)


def gate_changes(raw):
    """A few uniform shifts in measurement thresholds. Each is applied to the full trajectory."""
    from engine.a21337_factors import MI

    variables = dict(
        adv=0.03,
        above20=0.03,
        above5=0.03,
        ratio=0.05,
        down=-0.001,
        up=0.001,
        micro=0.15,
        spread=0.1,
        micro_adv=0.03,
        micro_down=-0.006,
        micro_above=0.03,
        m1=0.1,
        body=0.1,
        gap=-0.1,
        dispersion=0.1,
    )
    for size in (-2, -1, 1, 2):
        x = raw.copy()
        for k, scale in variables.items():
            x[:, MI[k]] += scale * size
        yield rules.gates(x)[1]


def shifted_paths(a, policies, base, picks, names, gate):
    """Perturb the switch as well as the outer market gate. Only signal-day data are visible."""
    unique = {}
    for i, policy in enumerate(policies):
        if policy["switch"] not in ("single", "joint"):
            unique.setdefault(int(picks[i, 0]), policy)
    always = {}

    def single(source):
        sig = tuple(source[k] for k in ("family", "mask", "signal"))
        if sig not in always:
            k = sig[0]
            idx = read(OUT / (k + ".json")).index(list(sig[1:]))
            v = np.load(OUT / (k + ".npy"), mmap_mode="r")[idx].copy()
            old = np.load(DIR / (k + ".npy"), mmap_mode="r")[idx]
            v[: len(old)] = old
            always[sig] = v
        return always[sig]

    result = base.copy()
    for row, policy in unique.items():
        left, right = map(single, policy["signals"])
        result[row] = np.where(gate[names.index(policy["switch"]), :, None], left, right)
    return result


def replace_first(p, mask):
    out = p.copy()
    out[:, mask, :-1] = p[:, mask, 1:]
    out[:, mask, -1] = -1
    return out


def describe(z, robust=False):
    ret = z[..., ex.NS :: ex.NY].mean(axis=-1)
    dd = z[..., 6]
    wr = z[..., 1] / np.maximum(z[..., 0], 1)
    if robust:
        return (
            np.quantile(ret, 0.20, axis=0),
            np.quantile(dd, 0.80, axis=0),
            np.quantile(wr, 0.20, axis=0),
        )
    return ret, dd, wr


def evaluate():
    begin = perf_counter()
    a = offers.proxy(tape(), earlier=True)
    policies = read(shortlist.ROOT / "policies.json")
    metrics = pd.read_csv(shortlist.ROOT / "shortlist.csv").sort_values("id").reset_index(drop=True)
    assert len(metrics) == len(policies)
    p, g, c, asks = shortlist.assemble(a, policies)
    raw = factors.daily(a)
    gn, _ = rules.gates(raw)
    n = a.days.searchsorted("20200101")
    old = previous(a, policies, gn, g)
    p[:, :n] = old

    def run(year=START, end=DEV, mode=ex.RANGE, rank=p, gate=g, orders=c, offer=asks):
        return ladder.run(a, rank, gate, orders, year, end, mode, exits=offer)

    def add(key, array, robust=False):
        ret, dd, wr = describe(array, robust)
        for suffix, x in zip(("ann", "dd", "wr"), (ret, dd, wr)):
            metrics[key + "_" + suffix] = x

    print("history", p.shape, len(policies), flush=True)
    early = run(end=STOP)
    add("early", early)
    add("early_tick", run(end=STOP, mode=ex.RANGE_TICK))
    metrics["y2018"] = early[:, ex.NS]
    metrics["y2019"] = early[:, ex.NS + ex.NY]
    metrics["early_n"] = early[:, 0]
    add("full", run())
    add("model", run(year="20200101"))
    add("ordinary", run(mode=ex.DAY))
    add("full_tick", run(mode=ex.RANGE_TICK))
    add("full_late", run(mode=ex.RANGE_DELAY))
    add("full_worst", run(mode=ex.ADVERSE))
    assert np.array_equal(p, shifted_paths(a, policies, p, c, gn, g))
    add(
        "guard",
        np.stack([run(rank=shifted_paths(a, policies, p, c, gn, h), gate=h) for h in gate_changes(raw)]),
        True,
    )
    rng = np.random.default_rng(20261217)
    add(
        "replace",
        np.stack([run(rank=replace_first(p, rng.random(a.n) < 0.15)) for _ in range(24)]),
        True,
    )
    add("second", run(rank=replace_first(p, np.ones(a.n, bool))))
    v = c.copy()
    v[:, 2] = np.minimum(10, v[:, 2] + 1)
    add("plus", run(orders=v))
    # These years are in training for other tasks. Use them only as risk checks.
    metrics["regional"] = (
        0.4 * metrics.full_ann
        + 0.20 * metrics.full_tick_ann
        + 0.2 * metrics.guard_ann
        + 0.2 * metrics.replace_ann
    )
    metrics["reliability"] = (
        0.4 * metrics.full_dd
        + 0.2 * metrics.full_late_dd
        + 0.2 * metrics.guard_dd
        + 0.2 * metrics.replace_dd
    )
    metrics["support"] = (
        0.30 * (metrics.full_wr - 0.5)
        + 0.30 * (metrics.guard_wr - 0.5)
        + 0.40 * (metrics.replace_wr - 0.5)
    )
    metrics["stress"] = (
        0.65 * metrics.selection
        + 0.75 * metrics.regional
        + 1.05 * metrics.support
        - 1.15 * metrics.reliability
    )
    metrics["stress"] -= 0.75 * np.maximum(0.0, -metrics.early_ann) + 0.15 * np.maximum(
        0.0, metrics.ann - metrics.plus_ann - 0.30
    )
    metrics["stress"] -= 0.18 * np.maximum(0.0, metrics.ann - metrics.second_ann - 0.40)
    metrics["stress"] -= 0.20 * np.maximum(0.0, -metrics.full_worst_ann - 0.1)
    metrics.sort_values("stress", ascending=False, inplace=True, kind="stable")
    dest = shortlist.ROOT / "stress.csv"
    metrics.to_csv(dest, index=False, float_format="%.9g")
    print("elapsed", round(perf_counter() - begin, 1), flush=True)
    print(
        metrics.drop_duplicates(["family", "signal", "mask"])
        .head(13)[
            "id family mask signal switch gate entry ask stress ann y2018 y2019 full_ann full_wr full_dd guard_ann replace_ann second_ann".split()
        ]
        .round(3)
        .to_string(index=False)
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--prepare", nargs="+", choices=list(routing.FAMILIES))
    cli.add_argument("--evaluate", action="store_true")
    args = cli.parse_args()
    for name in args.prepare or []:
        prepare(name)
    if args.evaluate:
        evaluate()

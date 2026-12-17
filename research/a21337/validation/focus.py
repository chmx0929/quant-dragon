"""Inspect fill-conditioned scores, group and cash-flow variants in the same price grid."""

from __future__ import annotations

import argparse
import time
from itertools import product

import numpy as np
import pandas as pd

from . import blend, campaign as cp, factors, rules, learn, discount, flow, ladder, stability
from .data import OUT, tape, put, digest

# Simple means of robust cross-sectional scores. No in-year fitting.
BASKETS = {
    "basic": ("m050", "m100", "m160", "m200"),
    "near": ("m000", "m050", "m100"),
    "deep": ("m160", "m200", "m300"),
    "highwin": ("m100", "m200", "w100", "w200"),
    "cutloss": ("m100", "m200", "mneg", "w100"),
    "orders": ("ma100", "ma200", "m100", "m200"),
    "broad": ("m000", "m160", "m2", "m200", "w100", "w200", "ma100"),
    "safe": ("w100", "w200", "mneg", "mneg", "m160"),
}
ALTERNATES = {
    "smooth": ("m160s", "m160b", "m160", "m100", "m200"),
    "timing": ("m160", "mtape", "mnet", "mdeny"),
    "react": ("m100", "mshort", "m160", "mday"),
    "separate": ("mclose", "mnight", "m160", "m100"),
    "longer": ("m2", "m3", "m160", "w200"),
    "opportunity": ("ma100", "ma200", "ma300"),
    "distant": ("m200", "m300", "m400"),
}
MASKS = (
    "other",
    "safe",
    "hot",
    "liquid",
    "mid",
    "trend",
    "calm",
    "core",
    "major",
    "dip",
    "common",
    "resilient",
)
GATES = (
    "all",
    "safe",
    "steady",
    "healthy",
    "rotate",
    "leaders",
    "follow",
    "new_high",
    "warm",
    "small",
    "soft",
    "stress",
)
K = (1, 2, 3, 5)
CAPS = (-300, -225, -175, -125, -75, -40, 0)
HOLDS = (1, 2, 3)


def names(kind):
    if kind == "price":
        return list(discount.EXPERIMENTS), {**BASKETS, **ALTERNATES}
    if kind == "cashflow":
        return list(flow.LABELS), BASKETS
    raise ValueError(kind)


def recipe(kind):
    models, blends = names(kind)
    keys = models + list(blends)
    mixes = ("basic", "deep", "near", "highwin", "orders", "broad")
    keys += [k + "_" + suffix for k in mixes for suffix in ("calm", "grow", "small")]
    if kind == "cashflow":
        keys += ["basic_" + f for f in ("inflow", "diff", "big", "club", "contra", "thin", "crowd")]
    return [(m, k) for k in keys for m in MASKS]


def decompose(kind, key):
    return names(kind)[1].get(key.split("_")[0], (key.split("_")[0],))


def sources(a, kind, configs, start=2020):
    required = set(s for _, key in configs for s in decompose(kind, key))
    folder = discount.ROOT if kind == "price" else flow.ROOT
    return {name: discount.predictions(a, name, start, destination=folder) for name in sorted(required)}


def masks(b, ok):
    m = rules.masks(b, ok)
    normal = m["other"]
    micro = b["rank_cap"]
    safe = m["safe"]
    m.update(
        core=normal & (b["core"] > 0) & (b["n"] >= 3),
        major=normal & (micro > 0.17) & (b["amount"] >= 0.3),
        dip=normal & (b["loc"] < 0.45) & (b["r1"] < 2),
        common=normal & (b["turnover_avg20"] < 5) & (b["locked_days20"] < 2),
        resilient=safe & (micro >= 0.05) & (micro < 0.85) & (b["amount"] > 0.1),
    )
    return m


def day_rank(kind, raw, x, ok, configs, k, z=None):
    b = rules.split(x)
    m = masks(b, ok)
    vals = raw.copy()
    std = {key: blend.zscore(v, ok) for key, v in raw.items()}
    rs = rules.scores(b)
    adjust = dict(calm=rs["neutral"], grow=rs["broad"], small=rs["stable"])
    if kind == "cashflow":
        v = {key: z[:, i] for i, key in enumerate(flow.COLUMNS)}
        adjust.update(
            inflow=v["f_net"],
            diff=v["peer_f_net_delta"],
            big=v["f_big"],
            club=v["peer_f_net"] + v["peer_f_big"],
            contra=-v["f_net"],
            thin=-v["f_free20"],
            crowd=-v["f_small5"] - v["peer_f_small"],
        )
    for key, names0 in names(kind)[1].items():
        if set(names0) <= std.keys():
            vals[key] = sum(std[h] for h in names0) / len(names0)
    by = {}
    for i, (mask, key) in enumerate(configs):
        by.setdefault(key, []).append((i, mask))
    out = np.full((len(configs), k), -1, np.int16)
    for key, terms in by.items():
        root, _, suffix = key.partition("_")
        score = vals[root]
        if suffix:
            score = score + 0.35 * blend.zscore(adjust[suffix], ok)
        ids = np.flatnonzero(np.isfinite(score) & ok)
        order = ids[np.argsort(-score[ids], kind="stable")]
        for i, mask in terms:
            ix = order[m[mask][order]][:k]
            out[i, : len(ix)] = ix
    return out


def build(a, kind, start=2020, stop=2023, k=10, custom=None):
    configs = recipe(kind) if custom is None else custom
    pred = sources(a, kind, configs, start)
    z = flow.get(a) if kind == "cashflow" else None
    x = factors.get(a)
    valid = learn.eligible(a) if z is None else flow.eligible(a, z)
    out = np.full((len(configs), a.n, k), -1, np.int16)
    lo = int(a.days.searchsorted(str(start) + "0101"))
    hi = int(a.days.searchsorted(str(stop + 1) + "0101"))
    for t in range(lo, hi):
        vals = {name: p[t] for name, p in pred.items()}
        out[:, t] = day_rank(
            kind, vals, x[t - 60], valid[t], configs, k, None if z is None else z[t - 60]
        )
    return configs, out


def design(size, gn):
    return np.asarray(
        [
            [i, gn.index(g), k, c, h, 0, 0, 0, s * (h + 1), 10000]
            for i, g, s, k, c, h in product(range(size), GATES, range(2), K, CAPS, HOLDS)
        ],
        np.int32,
    )


def grid(name, batch=18):
    tic = time.perf_counter()
    a = tape()
    specs, p, gn, g = cp.inputs(a, name)
    rows = design(batch, gn)
    total = int(len(p) * len(rows) // batch)
    print(name, "start", len(specs), total, flush=True)
    dest = OUT / "campaign" / name
    dest.mkdir(exist_ok=True, parents=True)
    records = [[], []]
    array_shape = (len(GATES), 2, len(K), len(CAPS), len(HOLDS), len(cp.FIELDS))
    for i in range(0, len(p), batch):
        count = min(batch, len(p) - i)
        subset = rows[: count * len(rows) // batch]
        st = ladder.run(a, p[i : i + count], g, subset)
        data = cp.pack(st).reshape((count, *array_shape))
        score = np.clip(data[..., 0], -0.6, 1.0)
        a1 = stability.smooth(score, 4, stability.weights(len(CAPS)))
        a2 = stability.smooth(a1, 3, stability.weights(len(K)))
        local = 0.68 * a2 + 0.32 * stability.smooth(a2, 5, stability.weights(len(HOLDS)))
        b = 0.16 * score + 0.14 * a1 + 0.70 * local - 0.35 * np.maximum(0, score - local - 0.06)
        b[(data[..., 3] < 90) | (data[..., 2] > 0.30) | (data[..., 20:24].min(axis=-1) < 6)] = -9
        for u, j, s in product(range(count), range(len(GATES)), range(2)):
            z = b[u, j, s]
            top = np.unravel_index(z.argmax(), z.shape)
            if z[top] <= -0.5:
                continue
            k, c, h = top
            key = (u, j, s, *top)
            row = dict(
                family=name,
                i=i + u,
                mask=specs[i + u][0],
                signal=specs[i + u][1],
                gate=GATES[j],
                slots=K[k],
                bid=CAPS[c],
                sell=f"{HOLDS[h]}/0/0/0",
                slices=s * (HOLDS[h] + 1),
                robust=b[key],
                local=local[key],
            )
            row.update(zip(cp.FIELDS, data[key]))
            records[s].append(row)
        if i % (batch * 6) == 0:
            print(i, round(time.perf_counter() - tic, 2), flush=True)
    for idx, filename in enumerate(("stable", "stagger")):
        table = pd.DataFrame(records[idx]).sort_values("robust", ascending=False, kind="stable")
        table["wr"] = table.w / table.n
        table["capital"] = np.expm1(table.ann.astype(float) * 4)
        table.to_csv(dest / (filename + ".csv"), index=False, float_format="%.8g")
    put(
        dest / "manifest.json",
        dict(
            ranks=digest(OUT / (name + ".npy")),
            slots=K,
            caps=CAPS,
            holds=HOLDS,
            gates=GATES,
            size=total,
            engine=digest(ladder.__file__),
        ),
    )
    print(name, "finished", round(time.perf_counter() - tic, 1), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("price", "cashflow"))
    parser.add_argument("--review", action="store_true")
    opt = parser.parse_args()
    cfg, picks = build(tape(), opt.kind)
    put(OUT / (opt.kind + ".json"), cfg)
    np.save(OUT / (opt.kind + ".npy"), picks)
    grid(opt.kind)
    if opt.review:
        from . import scrutiny

        scrutiny.run(opt.kind)

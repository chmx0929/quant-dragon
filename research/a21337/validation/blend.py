"""Cross-sectional blending. Inputs contain scores generated strictly in the forecast year."""

import argparse
import time

import numpy as np
from scipy.special import ndtri

from engine.a21337_factors import rank_1d
from . import factors, learn, neural, rules
from .data import OUT, tape, put


TREES = {
    "short": ("net1", "win1", "high1"),
    "swing": ("net3", "win3", "net6", "high4"),
    "alpha": ("net1", "net3", "high1", "high4", "dip1", "net6"),
    "balanced": ("net1", "net3", "high1", "win1", "win3", "dip1", "dip3"),
    "wins": ("win1", "win3", "dip3"),
    "quality": ("win1", "win3", "net1", "risk3", "risk3"),
    "gap": ("open1", "open3", "dip1"),
    "dip": ("dip1", "dip3", "net1", "win1"),
    "overlap": ("net1", "high1", "open1", "open3", "net3", "win3"),
    "patient": ("net6", "net3", "high4", "win3", "dip3", "risk3"),
    "selective": ("win1", "net1", "dip1", "risk3", "open1"),
}
RESTRICTIONS = "base peer safe other micro liquid hot strong calm weak mid bigger tiny trend fall lag rising under pull fast".split()
BROAD = "base peer safe other micro liquid hot calm".split()


def zscore(v, ok):
    return ndtri(np.clip(rank_1d(v, ok), 0.0005, 0.9995))


def ensembles(kind):
    if kind == "trees":
        return TREES
    if kind == "neural":
        return {
            "nn": ("nnet", "nwin", "nall"),
            "riskadj": ("nnet", "nwin", "nsafe", "nsafe"),
            "nshort": ("n1", "n1w", "ndip"),
            "nplus": ("nall", "n1", "n3", "nwin"),
            "consensus": ("nnet", "nwin", "nall", "net1", "net3", "win1", "win3", "dip3"),
            "profit": ("nnet", "nall", "net1", "net3", "dip1", "high1", "high4"),
            "combo": ("n1", "n1w", "net1", "win1", "open1"),
            "voting": ("nwin", "n1w", "win1", "win3", "dip3"),
            "defensive": ("nwin", "nsafe", "risk3", "win1", "net1", "nnet"),
            "long": ("n3", "nwin", "high4", "net6", "net3", "win3", "dip3"),
        }
    raise ValueError(kind)


def raw_names(kind):
    if kind == "trees":
        return list(learn.TASKS)
    return ["nnet", "nwin", "nsafe", "nall", "n1", "n3", "ndip", "n1w", "large", "compact"]


def required(kind, keys=None):
    blends = ensembles(kind)
    need = set()
    for k in keys if keys is not None else raw_names(kind) + list(blends):
        if k.endswith("_calm") or k.endswith("_value") or k.endswith("_trend"):
            k = k.rsplit("_", 1)[0]
        need.update(blends.get(k, (k,)))
    return need


def sources(a, kind, keys=None, start=2020):
    need = required(kind, keys)
    raw = {k: learn.predictions(a, k, start) for k in sorted(need & learn.TASKS.keys())}
    if kind == "neural":
        p = {k: neural.predictions(a, k, start) for k in neural.PARAMS}
        raw["large"] = (p["wide"][:, :, 0] + p["wide2"][:, :, 0]) * 0.5
        raw["compact"] = p["light"][:, :, 0]
        mean = sum(p.values()) / len(p)
        for i, k in enumerate(raw_names(kind)[:8]):
            raw[k] = mean[:, :, i]
    return raw


def specs(kind):
    keys = raw_names(kind)
    combined = list(ensembles(kind))
    mix = (
        ("balanced", "quality", "short", "patient", "alpha", "wins")
        if kind == "trees"
        else ("nn", "consensus", "defensive", "profit")
    )
    augmented = [name + "_" + flavor for name in mix for flavor in ("calm", "value", "trend")]
    return [
        (m, k)
        for k in keys + combined + augmented
        for m in (RESTRICTIONS if k in combined or k in keys[:4] else BROAD)
    ]


def scores(kind, raw, b, ok):
    std = {k: zscore(v, ok) for k, v in raw.items()}
    combined = {
        k: sum(std[m] for m in names) / len(names)
        for k, names in ensembles(kind).items()
        if set(names) <= std.keys()
    }
    v = {k: q for k, q in raw.items()}
    v.update(combined)
    f = rules.scores(b)
    for flavor, name in (("calm", "neutral"), ("value", "stable"), ("trend", "broad")):
        r = zscore(f[name], ok)
        for tag, signal in combined.items():
            v[tag + "_" + flavor] = signal + 0.40 * r
    return v


def ranks(kind, raw, x, ok, configs, k):
    b = rules.split(x)
    masks = rules.masks(b, ok)
    vals = scores(kind, raw, b, ok)
    out = np.full((len(configs), k), -1, np.int16)
    by = {}
    for i, (mask, key) in enumerate(configs):
        by.setdefault(key, []).append((i, mask))
    for name, items in by.items():
        score = vals[name]
        ix = np.flatnonzero(ok & np.isfinite(score))
        order = ix[np.argsort(-score[ix], kind="stable")]
        for idx, key in items:
            r = order[masks[key][order]][:k]
            out[idx, : len(r)] = r
    return out


def build(a, kind, start=2020, stop=2023, k=10, custom=None):
    tic = time.perf_counter()
    cfg = specs(kind) if custom is None else custom
    x = factors.get(a)
    ok = learn.eligible(a)
    p = np.full((len(cfg), a.n, k), -1, np.int16)
    raw = sources(a, kind, [q[1] for q in cfg], start)
    lo = int(a.days.searchsorted(str(start) + "0101"))
    hi = int(a.days.searchsorted(str(stop + 1) + "0101"))
    for t in range(lo, hi):
        values = {key: pred[t] for key, pred in raw.items()}
        p[:, t] = ranks(kind, values, x[t - 60], ok[t], cfg, k)
        if (t - lo) % 240 == 0:
            print(t, a.days[t], round(time.perf_counter() - tic, 1), flush=True)
    print("ranked", kind, p.shape, round(time.perf_counter() - tic, 1), flush=True)
    return cfg, p


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("kind", choices=("trees", "neural"))
    cli.add_argument("--campaign", action="store_true")
    args = cli.parse_args()
    src = tape()
    meta, picks = build(src, args.kind)
    put(OUT / (args.kind + ".json"), meta)
    np.save(OUT / (args.kind + ".npy"), picks)
    if args.campaign:
        from . import campaign, stability

        campaign.run(args.kind)
        stability.report(args.kind)

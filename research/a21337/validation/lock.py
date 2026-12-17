"""Seal one decision before opening the later dates. Training code never imports later answers."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import blend, focus, learn, neural, pack, rules, shortlist
from .data import ROOT, OUT, STORE, DEV, END, tape, digest, put, read

FILE = OUT / "freeze.json"
PATH = Path(__file__).resolve().parent
SOURCES = """data references auction continuity factors execution ladder learn neural discount flow pack rules blend focus
campaign stability stagger scrutiny offers routing shortlist neighborhood prehistory choice lock incumbent evidence controls""".split()
GUARD = dict(
    min_exits=70,
    min_entry_days=50,
    min_winning_years=2,
    min_win_rate=0.50,
    max_drawdown=0.30,
    require_positive=["day", "tick", "range", "drop_best_5_days"],
    no_switch_after_review=True,
)
CONTROL_NAMES = [
    "tuned2026_original",
    "tuned2026_range",
    "tuned2026_day",
    "tuned2026_open",
    "tuned2026_tick",
    "tuned2026_defer",
    "same_mask_random",
    "size_and_volatility_matched",
    "next_rank_group",
    "no_gate",
    "no_ask",
    "all_basic",
    "peer_only",
]
SCENARIOS = [
    "day",
    "touch",
    "open",
    "limit",
    "tick",
    "defer",
    "delay",
    "proxy",
    "range",
    "exact",
    "no_improvement",
    "starts",
    "random_missing_10pct",
    "price_neighborhood",
    "yearly_fresh",
]


def models(policy):
    result = set()
    for s in policy["signals"]:
        family = s["family"]
        key = s["signal"]
        if family in ("trees", "neural"):
            result.update(blend.required(family, [key]) & learn.TASKS.keys())
            if family == "neural":
                result.update(neural.PARAMS)
        elif family in ("cashflow", "price"):
            prefix = "flow_" if family == "cashflow" else ""
            result.update(prefix + k for k in focus.decompose(family, key))
        elif family != "rules":
            raise ValueError(family)
    return sorted(result)


def train_commands(policy, threads):
    names = models(policy)
    family = [
        ("learn", "models", set(learn.TASKS) & set(names)),
        ("neural", "models", set(neural.PARAMS) & set(names)),
        ("discount", "tasks", set(pack.discount.EXPERIMENTS) & set(names)),
        ("flow --prepare --train", "tasks", {k[5:] for k in names if k.startswith("flow_")}),
    ]
    return [
        f"{mod} --start 2024 --stop 2026 --threads {threads} --{opt} {' '.join(sorted(tasks))}"
        for mod, opt, tasks in family
        if tasks
    ]


def sources():
    paths = [PATH / (base + ".py") for base in SOURCES]
    paths.extend(
        (
            PATH / "PROTOCOL.md",
            ROOT / "engine/a21337_factors.py",
            ROOT / "engine/a21337_predict.py",
            ROOT / "engine/a21337_flow.py",
            PATH.parent / "tuned2026/model.py",
            PATH.parent / "tuned2026/spec.py",
        )
    )
    return {p.relative_to(ROOT).as_posix(): digest(p) for p in paths}


def seal(identifier, rationale):
    if FILE.exists():
        raise FileExistsError("One production candidate is already locked")
    assert len(rationale) > 20 and not (OUT / "later/factors.npy").exists()
    p = shortlist.ROOT / "policies.json"
    records = read(p)
    if not 0 <= identifier < len(records):
        raise ValueError(identifier)
    policy = records[identifier]
    chosen = read(p.with_name("selected.json"))
    assert identifier == chosen["id"] and policy == chosen["decision"], (
        "Require the approved development ranking"
    )
    names = models(policy)
    dev_models = {}
    for year in range(2018, 2024):
        year_info = {}
        for key in names:
            home = pack.source(key, year)
            meta = read(home / ("note.json" if key in neural.PARAMS else "provenance.json"))
            assert meta["latest_label"] <= meta["cut"] < str(year) + "0101"
            assert meta["risk_revision"] == read(STORE / "continuity.json")["checksum"]
            year_info[key] = dict(cut=meta["cut"], latest=meta["latest_label"], hash=meta["model"])
        dev_models[year] = year_info
    ranks = {s["family"] for s in policy["signals"]}
    checks = [
        p,
        p.with_name("shortlist.csv"),
        p.with_name("stress.csv"),
        p.with_name("neighborhood.csv"),
        p.with_name("results.csv"),
        p.with_name("selected.json"),
        STORE / "index.json",
        STORE / "continuity.json",
        STORE / "preopen.json",
        OUT / "early/manifest.json",
    ]
    checks.extend(
        (
            OUT.parent / "preopen/index.json",
            OUT.parent / "extra/fingerprints.json",
            OUT / "early/auction_proxy.npy",
            OUT / "early/auction_prior.npy",
        )
    )
    if "cashflow" in ranks:
        checks.append(OUT / "flow/early/index.json")
    checks.extend(OUT / "prior" / (k + ".json") for k in sorted(ranks))
    checks.extend(OUT / (s + ext) for s in sorted(ranks) for ext in (".npy", ".json"))
    obj = dict(
        version=1,
        utc=datetime.now(timezone.utc).isoformat(),
        selection_id=identifier,
        develop=["20200101", DEV],
        validation=["20240101", END],
        purge_sessions=learn.EMBARGO,
        release_2027=dict(signal_from="20270101", train_end=END, embargo=19),
        training="expand from 2017, refit once before each year's first trading day with matured labels only",
        decision=policy,
        reason=rationale,
        execution="strict-through daily limits, reserve at bid, adverse in-range if opening missing, no T+0, no unsettled sales",
        baseline="tuned2026",
        models=names,
        annual_models=dev_models,
        controls=CONTROL_NAMES,
        modes=SCENARIOS,
        review=GUARD,
        sources=sources(),
        artifacts={f.relative_to(ROOT).as_posix(): digest(f) for f in checks},
    )
    put(FILE, obj)
    with FILE.with_suffix(".sha256").open("x", encoding="ascii") as f:
        f.write(digest(FILE) + "\n")
    print("sealed", digest(FILE), obj["utc"], flush=True)
    print(*train_commands(policy, 12), sep="\n", flush=True)


def verified():
    if FILE.with_suffix(".sha256").read_text(encoding="ascii").strip() != digest(FILE):
        raise ValueError("The frozen manifest has changed")
    lock = read(FILE)
    for area in ("sources", "artifacts"):
        for name, value in lock[area].items():
            if digest(ROOT / name) != value:
                raise ValueError("Lock source changed: " + name)
    assert lock["models"] == models(lock["decision"])
    assert lock["validation"] == ["20240101", END]
    return lock


def combine(ranks, policy, gn, g):
    out = ranks[0].copy()
    if policy["switch"] == "single":
        assert len(ranks) == 1
    elif policy["switch"] == "joint":
        assert policy["slots"] <= 3
        out[:] = -1
        out[:, :3] = shortlist.routing.join(*ranks, None, "joint")
    else:
        out = shortlist.routing.join(*ranks, g[gn.index(policy["switch"])], "route")
    return out


def generate(a, policy):
    """Full and development runs share the same development picks, only the locked recipe is extended."""
    first = int(a.days.searchsorted("20240101"))
    ranks = []
    for s in policy["signals"]:
        kind = s["family"]
        key = [s["mask"], s["signal"]]
        result = np.full((a.n, 10), -1, np.int16)
        specs = read(OUT / (kind + ".json"))
        result[:first] = np.load(OUT / (kind + ".npy"), mmap_mode="r")[specs.index(key), :first]
        if first < a.n:
            mod = {"rules": rules, "trees": blend, "neural": blend, "price": focus, "cashflow": focus}[
                kind
            ]
            params = (a,) if mod is rules else (a, kind)
            _, p = mod.build(*params, start=2024, stop=2026, k=10, custom=[tuple(key)])
            result[first:] = p[0, first:]
        ranks.append(result)
    gn, g = rules.gates(rules.factors.daily(a))
    chosen = combine(ranks, policy, gn, g)
    return np.stack([chosen, *ranks]), g[gn.index(policy["gate"])], gn, g


def prepare():
    policy = verified()["decision"]
    a = tape(END)
    ranks, gate, gn, g = generate(a, policy)
    file = OUT / "evaluation" / "signals.npz"
    file.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        file, ranks=ranks, gate=gate, names=gn, market=g, dates=a.days, freeze=digest(FILE)
    )
    put(file.with_suffix(".json"), dict(sha256=digest(file), freeze=digest(FILE)))


def use(a):
    lock = verified()
    file = OUT / "evaluation" / "signals.npz"
    assert digest(file) == read(file.with_suffix(".json"))["sha256"]
    with np.load(file) as z:
        assert z["freeze"].item() == digest(FILE) and np.array_equal(a.days, z["dates"])
        return lock["decision"], z["ranks"], z["gate"], z["names"].tolist(), z["market"]


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--pick", type=int)
    cli.add_argument("--reason")
    cli.add_argument("--prepare", action="store_true")
    cfg = cli.parse_args()
    if cfg.pick is not None:
        seal(cfg.pick, cfg.reason)
    elif cfg.prepare:
        prepare()
    else:
        print(verified()["decision"])

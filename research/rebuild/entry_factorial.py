"""Enumerate V7 breakout entries on the frozen, pre-ranking candidate tape.

python -m research.rebuild.entry_factorial

Rows comprise every candidate captured under the broad envelope, including
unfilled first choices. An optional filter never turns a failed open into a
substitute order. Mask bits mean deletion, in DELETIONS insertion order.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import itertools
import json
import math
import pickle
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.rebuild import v7_alignment_entry as entry
from research.rebuild import v7_frontier as study


OUT = entry.ROOT / "reports/v7_factorial/entry"
LEVELS = {"pct_b": (6., 5.5), "vol_b": (1.1, 1.), "min_amt": (125e6, 100e6)}
CONTROL = "d00_p6_v1.1_a125000000__any__any"


def _number(value):
    n = float(value)
    return str(int(n)) if n.is_integer() else str(n)


def decode_profile(name):
    rule, stock, industry = name.split("__")
    mask, pct, volume, amount = rule.split("_")
    bits = int(mask.removeprefix("d"), 16)
    if not 0 <= bits < 1 << len(entry.DELETIONS) or stock not in entry.STATES or industry not in entry.STATES:
        raise ValueError(f"Invalid profile {name}")
    disabled = [k for i, k in enumerate(entry.DELETIONS) if bits & (1 << i)]
    params = {k: v for key in disabled for k, v in entry.DELETIONS[key].items()}
    params.update(pct_b=float(pct.removeprefix("p")), vol_b=float(volume.removeprefix("v")),
                  min_amt=float(amount.removeprefix("a")))
    return {"disabled": disabled, "params": params, "stock": stock, "industry": industry}


def _settings(levels, tape):
    levels = LEVELS if levels is None else levels
    if set(levels) != set(LEVELS):
        raise ValueError(f"Supply levels for each of {list(LEVELS)}")
    for field in LEVELS:
        choices = levels[field]
        if not choices or len(choices) != len(set(choices)) or any(
            not math.isfinite(v) or v < tape["broad"][field] for v in choices
        ):
            raise ValueError(f"{field} levels must be unique and inside the candidate envelope")
    return itertools.product(*(levels[field] for field in LEVELS))


def build_entries(tape, base, days, *, levels=None, stock_states=None, industry_states=None):
    """Return order IDs, a unique order matrix (sessions in days), and all aliases."""
    if tape["windows"] != {k: list(v) for k, v in entry.WINDOWS.items()} or tape["broad"] != entry.BROAD:
        raise ValueError("Unexpected tape envelope or moving-average windows")
    if list(days) != sorted(set(days)):
        raise ValueError("Day axis must be strictly increasing")
    params = base["meta"]["params"]
    settings = _settings(levels, tape)
    states = list(itertools.product(
        entry.STATES if stock_states is None else stock_states,
        entry.STATES if industry_states is None else industry_states,
    ))
    if not states or len(set(states)) != len(states) or any(n not in entry.STATES for s in states for n in s):
        raise ValueError("Moving-average states must be nonempty, unique, and known")

    # Two stable sorts preserve kernel visitation order for tied rank on a day.
    ranked = sorted(tape["rows"], key=lambda r: r["rank"], reverse=True)
    ranked.sort(key=lambda r: r["buy_day"])
    if not ranked:
        raise ValueError("Candidate tape is empty")
    ids = {(r["buy_day"], r["code"]): i for i, r in enumerate(ranked, start=1)}
    if len(ids) != len(ranked):
        raise ValueError("Duplicate candidate on a signal day")
    # Order IDs increase from best to worst inside each day. Min chooses the
    # same first candidate as the official rank. The sentinel is never an ID.
    n = len(ranked)
    dtype = np.uint16 if n < np.iinfo(np.uint16).max else np.uint32
    missing = np.iinfo(dtype).max
    positions = np.arange(1, n + 1, dtype=dtype)
    days_seen = [r["buy_day"] for r in ranked]
    starts = np.flatnonzero(np.r_[True, np.asarray(days_seen[1:]) != days_seen[:-1]])
    day_index = {d: i for i, d in enumerate(days)}
    session = [day_index[days_seen[i]] for i in starts]
    cache = {}
    for side, state_names in (("stock", {s for s, _ in states}), ("industry", {i for _, i in states})):
        for state in state_names:
            cache[side, state] = np.array([entry.allowed(r[side], state) for r in ranked])
    aligned = np.array([
        np.where(cache["stock", s] & cache["industry", i], positions, missing) for s, i in states
    ], dtype=dtype)

    # A bit is set if the corresponding enabled baseline condition rejects a
    # candidate. Reuse the tape's scalar qualifies() so missing-data semantics
    # and strict versus inclusive threshold comparisons are consistent.
    failures = np.zeros(n, dtype=np.uint16)
    broad = params | entry.BROAD
    for bit, deletion in enumerate(entry.DELETIONS.values()):
        single = broad | {k: params[k] for k in deletion}
        failures |= np.array([not entry.qualifies(r, single) for r in ranked], dtype=np.uint16) << bit
    count_masks = 1 << len(entry.DELETIONS)
    unique = defaultdict(list)
    schedules = np.zeros((len(states), len(days)), dtype=dtype)
    for pct, volume, amount in settings:
        threshold = broad | dict(pct_b=pct, vol_b=volume, min_amt=amount)
        passes = np.array([entry.qualifies(r, threshold) for r in ranked])
        rule = f"p{_number(pct)}_v{_number(volume)}_a{_number(amount)}"
        for mask in range(count_masks):
            keep = passes & ((failures & (count_masks - 1 - mask)) == 0)
            eligible = np.where(keep, aligned, missing)
            first = np.minimum.reduceat(eligible, starts, axis=1)
            first[first == missing] = 0
            schedules[:, session] = first
            for row, (stock, industry) in zip(schedules, states, strict=True):
                unique[row.tobytes()].append(f"d{mask:02x}_{rule}__{stock}__{industry}")
    matrix = np.frombuffer(b"".join(unique), dtype=dtype).reshape(-1, len(days))
    return ids, matrix, list(unique.values())


def _digest(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def load_entries(directory=OUT):
    """Load the matrix and all aliases after checking the cache manifest."""
    directory = Path(directory)
    manifest = study.read(directory / "manifest.json")
    for file, sha in manifest["files"].items():
        if _digest(directory / file) != sha:
            raise ValueError(f"Entry cache fingerprint mismatch: {file}")
    with gzip.open(directory / "profiles.json.gz", "rt", encoding="utf8") as fp:
        data = json.load(fp)
    ids = {tuple(k): i for i, k in enumerate(data["keys"], 1)}
    with np.load(directory / "orders.npz", allow_pickle=False) as f:
        matrix = f["orders"]
    if matrix.shape != (manifest["unique"], len(manifest["days"])) or len(data["aliases"]) != len(matrix):
        raise ValueError("Entry cache axes do not match")
    return ids, matrix, data["aliases"]


def generate(out=OUT):
    tape_path = entry.OUT / "tape.json"
    panel_path = entry.ROOT / "reports/v7_alignment/exit/panel.pkl"
    tape = study.read(tape_path)
    base = study.read(entry.BASE)
    with panel_path.open("rb") as fp:
        panel = pickle.load(fp)
    panel_base = panel_path.parent / "baseline_train_net.json"
    if (tape["base_sha256"] != _digest(entry.BASE) or _digest(panel_base) != panel["base_sha"]
            or study.read(panel_base)["meta"]["params"] != base["meta"]["params"]
            or tape["cache_sha256"] != panel["market_sha"] or tape["cache_sha256"] != entry.CACHE_SHA
            or tape["industry_etf"] != base["meta"]["industry_etf"]["sha256"]
            or tape["industry_etf"] != panel["industry"]["sha256"] or tape["missing_bounds"]):
        raise ValueError("Tape, sector, reference strategy, or trade-calendar fingerprint mismatch")
    days = list(panel["days"])
    ids, matrix, aliases = build_entries(tape, base, days)
    keys = list(ids)
    baseline = next(i for i, names in enumerate(aliases) if CONTROL in names)
    orders = [keys[k - 1] for k in matrix[baseline] if k]
    expected_orders = study.read(entry.OUT / "orders.json")
    if (expected_orders["tape_sha256"] != _digest(tape_path)
            or orders != list(map(tuple, expected_orders["orders"][entry.CONTROL]))):
        raise ValueError("Control differs from independently ranked reference orders")
    lots = {(r["d"], r["c"]): r for r in tape["closed"] + tape["open"]}
    study.compare_direct(CONTROL, base, study.replay(orders, lots))
    out.mkdir(parents=True, exist_ok=True)
    with (out / "orders.tmp").open("wb") as fp:
        np.savez_compressed(fp, orders=matrix)
    (out / "orders.tmp").replace(out / "orders.npz")
    with gzip.open(out / "profiles.tmp", "wt", encoding="utf8", compresslevel=5) as fp:
        json.dump(dict(keys=keys, aliases=aliases), fp, separators=(",", ":"))
    (out / "profiles.tmp").replace(out / "profiles.json.gz")
    result = dict(days=days, rows=len(keys), unique=len(matrix), total=sum(map(len, aliases)),
                  levels=LEVELS, disabled_bits=list(entry.DELETIONS), states=list(entry.STATES),
                  control=CONTROL, control_unique=baseline, control_orders=len(orders),
                  market_sha256=tape["cache_sha256"], tape_sha256=_digest(tape_path),
                  panel_sha256=_digest(panel_path), base_sha256=tape["base_sha256"],
                  files={f: _digest(out / f) for f in ("orders.npz", "profiles.json.gz")})
    study.save(out / "manifest.json", result)
    print(f"{result['total']:,} profiles, {len(matrix):,} unique order schedules, {len(days)} sessions")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT)
    generate(parser.parse_args().out)

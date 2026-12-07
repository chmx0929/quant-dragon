"""Replay the complete registered entry × exit product. Store every distinct account.

python -m research.rebuild.factorial_scan [core|families]
scores.npy[sell_index, buy_schedule] stores cumulative log NAV at the three
cutoffs, plus counts and wins by EXIT period. aliases.json.gz maps every entry
profile to its row. Score files are local research outputs (Numba is required).
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import pickle
from pathlib import Path

import numpy as np
from numba import njit, prange, set_num_threads

from config.fees import report_roundtrip_pct
from research.rebuild import entry_factorial as entry
from research.rebuild import exit_factorial as exits
from research.rebuild import v7_alignment_entry as original
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as ma
from research.rebuild.v7_ma_joint import CUTOFF

OUT = original.ROOT / "reports/v7_factorial"
DESIGN = original.ROOT / "research/frontier/factorial_design_20261207.json"
SCORE = np.dtype([("log_nav", "<f8", 3), ("n", "<u2", 3), ("wins", "<u2", 3)])


def read_book(group):
    if group == "families":
        from research.rebuild.factorial_families import family_book
        return family_book()
    ids, matrix, aliases = entry.load_entries()
    manifest = study.read(entry.OUT / "manifest.json")
    if manifest["tape_sha256"] != ma.digest(ma.TAPE) or manifest["panel_sha256"] != ma.digest(ma.panel_path()):
        raise ValueError("Entry cache source differs")
    grid = exits.ExitGrid()
    if manifest["days"] != grid.days:
        raise ValueError("Buy and sell calendars differ")
    return ids, matrix, aliases, np.arange(len(ids) + 1), np.ones(len(ids) + 1), grid, entry.CONTROL


@njit(cache=True, parallel=True)
def next_orders(matrix, valid):
    # On a failed first-choice open, another stock cannot replace it. The
    # calendar jumps directly to the next *subsequent* executable order.
    result = np.zeros((len(matrix), matrix.shape[1]+1), dtype=matrix.dtype)
    for i in prange(len(matrix)):
        upcoming = 0
        for d in range(matrix.shape[1]-1, -1, -1):
            lot = matrix[i, d]
            if valid[lot]:
                upcoming = lot
            result[i, d] = upcoming
    return result


@njit(cache=True, parallel=True)
def replay_block(next_order, dep, logs, phase, won, out):
    for i in prange(len(next_order)):
        for j in range(len(dep)):
            first, second, full = 0., 0., 0.
            n = np.zeros(4, np.uint16)
            wins = np.zeros(4, np.uint16)
            lot = next_order[i, 0]
            while lot:
                first += logs[j, lot, 0]
                second += logs[j, lot, 1]
                full += logs[j, lot, 2]
                p = phase[j, lot]
                n[p] += 1
                wins[p] += won[j, lot]
                lot = next_order[i, dep[j, lot]]
            row = out[j, i]
            row["log_nav"][0] = first
            row["log_nav"][1] = second
            row["log_nav"][2] = full
            for k in range(3):
                row["n"][k] = n[k]
                row["wins"][k] = wins[k]


def scan(group, threads):
    set_num_threads(threads)
    folder = OUT / group
    folder.mkdir(parents=True, exist_ok=True)
    ids, matrix, aliases, underlying, weights, grid, control = read_book(group)
    fee = report_roundtrip_pct(study.read(original.BASE))
    departures, _ = grid.endpoint(grid.baseline, ids, fee)
    valid = departures[underlying] >= 0
    # Ensure the compiled replay always advances even on same-open rotations.
    # Only sells after an entry may release capacity; unfinished lots use N.
    open_days = np.zeros(len(ids) + 1, dtype=int)
    for (day, _), num in ids.items():
        open_days[num] = grid.index[day]
    orders = next_orders(matrix, valid)
    del matrix
    sell = list(grid.specs)
    with gzip.open(folder / "aliases.json.gz", "wt", encoding="utf8", compresslevel=2) as f:
        json.dump(aliases, f, separators=(",", ":"))
    registration = dict(group=group, sell=sell, exits=grid.specs, days=grid.days, cutoffs=CUTOFF,
                        baseline_buy=control, baseline_sell=grid.baseline, cost_pct=fee,
                        unique_entries=len(aliases), entries=sum(map(len, aliases)),
                        market_sha256=ma.digest(ma.MARKET), design_sha256=ma.digest(DESIGN),
                        source_sha256={p.name: ma.digest(p) for p in (
                            Path(__file__), Path(exits.__file__), Path(entry.__file__),
                            Path(__file__).with_name("factorial_families.py"), ma.panel_path(), ma.TAPE)})
    study.save(folder / "design.json", registration)
    scores = np.lib.format.open_memmap(folder / "scores.pending.npy", mode="w+",
                                      dtype=SCORE, shape=(len(sell), len(aliases)))
    print(f"{group}: {len(aliases):,} unique buy schedules x {len(sell):,} exits", flush=True)
    batch = 12
    for lo in range(0, len(sell), batch):
        chunk = sell[lo:lo+batch]
        shape = (len(chunk), len(underlying))
        dep = np.empty(shape, np.int32)
        logs = np.empty((*shape, 3))
        phase = np.empty(shape, np.uint8)
        wins = np.empty(shape, np.uint8)
        for j, name in enumerate(chunk):
            departure, terms = grid.endpoint(name, ids, fee)
            if np.any((departure >= 0) & (departure <= open_days)) or not np.array_equal(
                    departure[underlying] >= 0, valid):
                raise ValueError(f"Invalid fill or departure {name}")
            dep[j] = departure[underlying]
            phase[j] = np.searchsorted(grid.cuts, dep[j])
            wins[j] = terms[underlying, 8]
            values = terms[underlying, ::3]
            partial = weights != 1
            values[partial] = np.log1p(weights[partial, None] * np.expm1(values[partial]))
            logs[j] = values
        replay_block(orders, dep, logs, phase, wins, scores[lo:lo+len(chunk)])
        if lo % (batch*20) == 0:
            print(f"{lo+len(chunk)}/{len(sell)}", flush=True)
    scores.flush()
    del scores
    (folder / "scores.pending.npy").replace(folder / "scores.npy")
    print(f"Completed {group}", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=("core", "families"), default="core", nargs="?")
    parser.add_argument("--threads", type=int, default=min(12, os.cpu_count() or 1))
    args = parser.parse_args()
    scan(args.group, args.threads)

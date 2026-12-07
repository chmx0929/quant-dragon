"""Capture alternative V7 buy families at the frozen production gates, before ranking.

python -m research.rebuild.factorial_families capture
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from collections import defaultdict
import itertools
import subprocess
import sys

import numpy as np

from research.rebuild import v7_alignment_entry as entry
from research.rebuild import v7_frontier as study
from research.rebuild import v7_ma_exit as exits

OUT = entry.ROOT / "reports/v7_factorial/families"
FAMILIES = {
    "B": {}, "C": {"types": "C"}, "A": {"types": "A"},
    "support28": {"entry_mode": "support"},
    "high20_retest": {"entry_mode": "pullback"},
    "ma7_retest": {"entry_mode": "ma7_pullback"},
    "high20": {"breakout_mode": "high20"}, "high60": {"breakout_mode": "high60"},
    "second5": {"second_entry_days": 5},
}


class FamilyTape(entry.Tape):
    def __init__(self, family, feature_filter, base):
        super().__init__(feature_filter, base)
        self.family = family

    def record(self, *args, **kwargs):
        super().record(*args, **kwargs)
        self.pending[-1]["type"] = FAMILIES[self.family].get("types", "B")

    def finish(self, trades, open_positions, missing, industry_meta):
        if missing or industry_meta["sha256"] != self.base["meta"]["industry_etf"]["sha256"]:
            raise ValueError("Unverified prices or sector data")
        # The exit grid only needs the original entry, the instrument and its sector.
        lots = [dict(c=t["code"], d=t["entry"], t=t["type"], sector=t["sector"],
                     entry_px=t["entry_px"], rr=t["rr"]) for t in trades]
        lots.extend({k:t.get(k) for k in ("c","d","t","sector","entry_px","rr")} for t in open_positions)
        study.save(OUT / (self.family + ".json"), dict(rows=self.rows, closed=lots, open=[],
                   market_sha256=entry.CACHE_SHA, industry_etf=industry_meta["sha256"],
                   base_sha256=exits.digest(entry.BASE), params=FAMILIES[self.family]))


def capture_one(name):
    from research.rebuild import topdown_v9
    base = study.read(entry.BASE)
    filt = entry.EntryFilter()
    sys.argv = [str(study.KERNEL), *exits.frozen_args(base, FAMILIES[name])]
    topdown_v9.main(candidate_study=FamilyTape(name, filt, base), entry_filter=filt)


def capture():
    OUT.mkdir(parents=True, exist_ok=True)
    def work(name):
        with (OUT / (name + ".log")).open("w", encoding="utf8") as log:
            subprocess.run([sys.executable, "-X", "utf8", "-m", "research.rebuild.factorial_families",
                            "one", name], cwd=entry.ROOT, check=True, stdout=log, stderr=subprocess.STDOUT)
        return name
    with ThreadPoolExecutor(max_workers=2) as pool:
        for name in pool.map(work, FAMILIES):
            print(name, flush=True)


def family_book():
    """Union any nonempty subset of signals, then pick the highest ranked candidate.

    If two signals nominate the same instrument at the same rank, use the
    first family in FAMILIES, allowing a full-strength signal to outrank A
    as listed for B and C. Cross-family ties on distinct stocks use code.
    """
    from research.rebuild.exit_factorial import ExitGrid
    signals = []
    lots = {}
    base_sha = exits.digest(entry.BASE)
    reference_etf = study.read(entry.BASE)["meta"]["industry_etf"]["sha256"]
    for name in FAMILIES:
        tape = study.read(OUT / (name + ".json"))
        if (tape["base_sha256"] != base_sha or tape["market_sha256"] != entry.CACHE_SHA
                or tape["industry_etf"] != reference_etf or tape["params"] != FAMILIES[name]):
            raise ValueError(f"Stale family {name}")
        for lot in tape["closed"]:
            key = lot["d"], lot["c"]
            if key in lots and (lot["entry_px"], lot["sector"]) != (lots[key]["entry_px"], lots[key]["sector"]):
                raise ValueError(f"Conflicting fill for {key}")
            lots[key] = lot
        for r in tape["rows"]:
            signals.append((name, r))
    merged = dict(closed=list(lots.values()), open=[], industry_etf=tape["industry_etf"])
    grid = ExitGrid(tape_path=merged)
    ids = {key:i for i,key in enumerate(sorted({(r["buy_day"], r["code"]) for _,r in signals}), 1)}
    # Add a second block of order IDs for half-allocation type A.
    n = len(ids)
    underlying = np.r_[np.arange(n + 1), np.arange(1,n + 1)]
    weights = np.r_[np.ones(n + 1), np.full(n, .5)]
    families = list(FAMILIES)
    family_id = {name:i for i,name in enumerate(families)}
    ranked = sorted(signals, key=lambda pair: (pair[1]["code"], family_id[pair[0]]))
    ranked.sort(key=lambda pair: pair[1]["rank"], reverse=True)
    ranks_by_id = np.zeros(len(ranked) + 1, np.int32)
    best = np.zeros((len(entry.STATES),len(entry.STATES),len(FAMILIES),len(grid.days)), np.int32)
    states = list(entry.STATES)
    for rank,(name,r) in enumerate(ranked, 1):
        ranks_by_id[rank] = ids[r["buy_day"],r["code"]] + (n if name == "A" else 0)
        st = [i for i,s in enumerate(states) if entry.allowed(r["stock"],s)]
        se = [i for i,s in enumerate(states) if entry.allowed(r["industry"],s)]
        # Iteration in decreasing rank guarantees that the first qualifying row wins.
        view = best[:,:,family_id[name],grid.index[r["buy_day"]]]
        ix = np.ix_(st,se)
        view[ix] = np.where(view[ix] == 0, rank, view[ix])
    none = len(ranked) + 1
    lookup = np.r_[ranks_by_id, 0]
    best[best == 0] = none
    dtype = np.uint16 if len(underlying) <= 65536 else np.uint32
    aliases = defaultdict(list)
    for s,b in itertools.product(range(len(states)), repeat=2):
        choices = [np.full(len(grid.days), none, np.int32)]
        for mask in range(1, 1 << len(families)):
            bit = (mask & -mask).bit_length() - 1
            selected = np.minimum(choices[mask ^ (1 << bit)], best[s,b,bit])
            choices.append(selected)
            row = lookup[selected].astype(dtype)
            tag = "+".join(name for i,name in enumerate(families) if mask & 1 << i)
            aliases[row.tobytes()].append(f"{tag}__{states[s]}__{states[b]}")
    matrix = np.frombuffer(b"".join(aliases), dtype=dtype).reshape(-1,len(grid.days))
    return ids, matrix, list(aliases.values()), underlying, weights, grid, "B__any__any"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("one", "capture"))
    parser.add_argument("family", choices=FAMILIES, nargs="?")
    args = parser.parse_args()
    if args.action == "capture":
        capture()
    else:
        if not args.family:
            parser.error("one requires a family")
        OUT.mkdir(parents=True, exist_ok=True)
        capture_one(args.family)

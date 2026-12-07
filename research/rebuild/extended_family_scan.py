"""Replay all registered family unions against every ordinary exit and risk overlay.

python -m research.rebuild.extended_family_scan prepare
python -m research.rebuild.extended_family_scan scan --backend opencl
python -m research.rebuild.extended_family_scan verify
"""
import argparse
import gzip
import hashlib
import json
import math
import pickle
import time
from copy import copy

import numpy as np
from numba import set_num_threads

from config.fees import report_roundtrip_pct
from research.rebuild import extended_factorial_scan as ext
from research.rebuild import exit_risk_factorial as risk
from research.rebuild import factorial_families as families
from research.rebuild import factorial_results as summary
from research.rebuild import factorial_scan as scan
from research.rebuild import v7_ma_exit as ma

OUT = scan.OUT / "extended_families"


def prepare():
    start = time.perf_counter()
    ids, matrix, aliases, underlying, weights, grid, control = scan.read_book("families")
    by_id = {v: k for k, v in ids.items()}
    used = sorted(int(v) for v in np.unique(matrix) if v and by_id[int(underlying[v])] in grid.row_for_key)
    source_rows = np.array([grid.row_for_key[by_id[int(underlying[v])]] for v in used])
    rows, source_for_order = np.unique(source_rows, return_inverse=True)
    # Assign distinct order IDs to A half allocations even when another family
    # buys precisely the same stock at precisely the same open.
    remap = np.zeros(len(underlying), np.uint16)
    if len(used) > np.iinfo(remap.dtype).max:
        raise ValueError("Order dictionary exceeds uint16")
    remap[used] = np.arange(1, len(used)+1)
    # All failures of the ranked first choice produce the same empty open.
    matrix = remap[matrix]
    unique = {}
    for row, names in zip(matrix, aliases, strict=True):
        unique.setdefault(row.tobytes(), []).extend(names)
    matrix = np.frombuffer(b"".join(unique), np.uint16).reshape(-1, len(grid.days))
    aliases = list(unique.values())
    keys = [(grid.source[r]["d"], grid.source[r]["c"]) for r in rows]
    sub = copy(grid)
    sub.source = [grid.source[r] for r in rows]
    sub.entry_days = grid.entry_days[rows]
    with ma.MARKET.open("rb") as f:
        market = pickle.load(f)
    risk_signal, risk_day, risk_price = risk.risk_tables(sub, market)
    del market
    n = len(grid.days)
    slots = np.arange(len(rows))
    price = np.full((len(rows), n+1), np.nan)
    for day, px in list(zip(risk_day, risk_price)) + list(zip(grid.exit_day[:, rows], grid.exit_px[:, rows])):
        known = price[slots, day]
        valid = np.isfinite(known)
        if np.any(valid & (known != px)):
            raise ValueError("Conflicting executable prices")
        price[slots, day] = px
    regular = list(grid.specs)
    ordinary = np.array([grid._outcomes(s)[2][rows] for s in regular], np.int16)
    risk_day = risk_day.astype(np.int16)
    classes = np.empty((len(risk_day), len(ordinary)), np.int32)
    reps, seen = [], {}
    for ri, day in enumerate(risk_day):
        for oi, other in enumerate(ordinary):
            combined = np.minimum(day, other)
            key = hashlib.blake2b(combined, digest_size=16).digest()
            idx = seen.get(key)
            if idx is None:
                idx = seen[key] = len(reps)
                reps.append((ri, oi))
            else:
                r, o = reps[idx]
                if not np.array_equal(combined, np.minimum(risk_day[r], ordinary[o])):
                    raise RuntimeError("Sale path digest collision")
            classes[ri, oi] = idx
    OUT.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT / "aliases.json.gz", "wt", encoding="utf8", compresslevel=2) as f:
        json.dump(aliases, f, separators=(",", ":"))
    np.savez_compressed(OUT / "paths.npz", keys=keys, entry_px=grid.entry_px[rows], entry_days=sub.entry_days,
                        prices=price, marks=grid.mark_px[:, rows], risk_days=risk_day, regular_days=ordinary,
                        risk_signal=risk_signal.astype(np.int16), reps=reps, classes=classes,
                        schedule=matrix, source_for_order=source_for_order, weights=weights[used])
    design = dict(days=grid.days, cuts=grid.cuts.tolist(), ordinary=regular, risks=risk.CONFIGS,
                  levels=risk.LEVELS, control=control, market=ma.MARKET_SHA, panel=ma.digest(ma.panel_path()),
                  family_inputs={k: ma.digest(families.OUT / (k+".json")) for k in families.FAMILIES},
                  paths_sha256=ma.digest(OUT / "paths.npz"), aliases_sha256=ma.digest(OUT/"aliases.json.gz"),
                  distinct_entries=len(aliases), nominal_entries=sum(map(len, aliases)), distinct_exits=len(reps),
                  reachable_open_lots=len(keys), distinct_weighted_lots=len(used),
                  elapsed_s=time.perf_counter()-start)
    ma.f.save(OUT / "design.json", design)
    print(f"{len(aliases):,} executable order schedules × {len(reps):,} exits in {design['elapsed_s']:.1f}s", flush=True)


class FamilyStudy(ext.Study):
    def __init__(self):
        self.design = ma.f.read(OUT / "design.json")
        for f, digest in (("paths.npz","paths_sha256"), ("aliases.json.gz","aliases_sha256")):
            if ma.digest(OUT/f) != self.design[digest]:
                raise ValueError(f"Extended family input changed: {f}")
        with np.load(OUT / "paths.npz") as data:
            self.risk, self.ordinary = data["risk_days"], data["regular_days"]
            prices, entry, marks = data["prices"], data["entry_px"], data["marks"]
            self.reps, self.classes = data["reps"], data["classes"]
            self.entry_days = data["entry_days"]
            self.weights, self.rows = data["weights"], data["source_for_order"]
            self.matrix = data["schedule"]
        fee = report_roundtrip_pct(ma.f.read(ma.BASE))/100
        gain = prices/entry[:,None]*(1-fee)
        mark = marks/entry[None,:]*math.sqrt(1-fee)
        self.prices = np.log(gain)
        self.marks = np.log(mark)
        self.half_prices = np.log(.5+.5*gain)
        self.half_marks = np.log(.5+.5*mark)
        self.partial = self.weights != 1
        if np.any(self.weights[self.partial] != .5):
            raise ValueError("Unregistered fractional allocation")
        self.multiplicity = np.bincount(self.classes.ravel(), minlength=len(self.reps))
        self.cuts = np.asarray(self.design["cuts"])
        valid = np.ones(len(self.rows) + 1, bool)
        valid[0] = False
        self.next = scan.next_orders(self.matrix, valid)
        self.max_count = int(np.count_nonzero(self.matrix, axis=1).max())
        if np.max(np.diff(np.r_[-1, self.cuts])) >= 1024:
            raise ValueError("10-bit per-period trade counts would overflow")
        with gzip.open(OUT / "aliases.json.gz", "rt", encoding="utf8") as f:
            self.aliases = json.load(f)
        self.buymult = np.array(list(map(len,self.aliases)),np.int64)
        self.control = next(i for i,names in enumerate(self.aliases) if self.design["control"] in names)
        self.bs = self.design["ordinary"].index(scan.exits.BASELINE)
        # Restate train_net using the independently computed ordinary-family score.
        regular = families.OUT
        manifest = ma.f.read(regular/"design.json")
        with gzip.open(regular/"aliases.json.gz", "rt", encoding="utf8") as f:
            base_col = next(i for i, names in enumerate(json.load(f)) if self.design["control"] in names)
        self.base = np.load(regular/"scores.npy", mmap_mode="r")[manifest["sell"].index(scan.exits.BASELINE),base_col].copy()
        d = self.base
        self.base_numbers = np.array([d["log_nav"][0],d["log_nav"][1]-d["log_nav"][0],d["log_nav"][2],
                                      *(d["wins"]/d["n"])[:2],d["wins"].sum()/d["n"].sum(),
                                      *((2*d["n"]+2)//3)[:2],math.ceil(2*int(d["n"].sum())/3),
                                      244/(self.cuts[0]+1),244/(self.cuts[1]-self.cuts[0])])
        base_path = self.classes[0,self.bs]*len(self.aliases)+self.control
        tested = self.item(base_path)
        for p, values in summary.periods(self.base).items():
            if tested[p] != values:
                raise ValueError(f"Zero-risk baseline differs for {p}: {tested[p]} != {values}")

    def block(self, indices):
        shape = len(indices), len(self.rows)+1
        depart = np.zeros(shape,np.int16)
        logs = np.zeros((*shape,3))
        counts = np.zeros(shape,np.uint64)
        rows = self.rows
        active = self.entry_days[rows]
        for j,ix in enumerate(indices):
            r, o = self.reps[ix]
            day = np.minimum(self.risk[r], self.ordinary[o])[rows]
            depart[j,1:] = day
            v = self.prices[rows,day]
            v[self.partial] = self.half_prices[rows[self.partial],day[self.partial]]
            for p,cut in enumerate(self.cuts):
                exited = day <= cut
                during = exited & ((day > self.cuts[p-1]) if p else True)
                counts[j,1:] |= during.astype(np.uint64) << (p*10)
                counts[j,1:] |= ((v>0)&during).astype(np.uint64) << (30+p*10)
                mark = np.where(self.partial, self.half_marks[p,rows],self.marks[p,rows])
                logs[j,1:,p] = np.where(exited,v,np.where(active<=cut,mark,0.))
        return depart,logs,counts


def validate_backend(study, device):
    """Check actual fractional accounts, cross-year marks and the GPU's reductions."""
    ids = np.unique(np.r_[0, study.classes[0, study.bs],
                           np.linspace(0, len(study.reps)-1, 15, dtype=int)])
    dep, logs, packed = study.block(ids)
    start = time.perf_counter()
    values, counts = device.run(dep, logs, packed)
    elapsed = time.perf_counter() - start
    sample = np.unique(np.r_[study.control, np.linspace(0,len(study.next)-1,75,dtype=int),
                             np.flatnonzero(study.next[:,0] == 0)[:1],
                             [i for i,names in enumerate(study.aliases) if "A__any__any" in names]])
    half, spans, open_end, empty, accounts = 0, 0, 0, 0, 0
    for j in range(len(ids)):
        for b in sample:
            wealth, code = np.zeros(3), 0
            lot = study.next[b,0]
            empty += int(lot == 0)
            while lot:
                subrow, x = study.rows[lot-1], dep[j,lot]
                half += int(study.weights[lot-1] == .5)
                spans += int(any(study.entry_days[subrow] <= cut < x for cut in study.cuts[:-1]))
                open_end += int(x == len(study.design["days"]))
                wealth += logs[j,lot]
                code += int(packed[j,lot])
                lot = study.next[b,x]
            np.testing.assert_allclose(values[j,b+1],wealth,atol=1e-12,rtol=0)
            if counts[j,b+1] != code:
                raise ValueError("GPU win/trade counts differ")
            accounts += 1
    if min(half, spans, open_end) == 0:
        raise ValueError(f"GPU parity sample missed an edge case: {half}, {spans}, {open_end}, {empty}")
    ma.f.save(OUT / "gpu_validation.json", dict(accounts=accounts, half_lots=half,
              lots_crossing_cut=spans, open_at_end=open_end, empty_accounts=empty,
              sample_paths=len(ids), wall_s=elapsed, accounts_per_second=len(ids)*len(study.next)/elapsed))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=("prepare","scan","verify"))
    ap.add_argument("--backend", choices=("cpu","opencl"), default="cpu")
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--batch", type=int, default=48)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--lookup", nargs=3)
    args = ap.parse_args()
    set_num_threads(args.threads)
    if args.action == "prepare":
        prepare()
    elif args.action == "scan":
        study = FamilyStudy()
        if args.backend == "opencl":
            from research.rebuild.factorial_opencl import Replay
            device = Replay(study.next)
            try:
                validate_backend(study, device)
                ext.run(args, study, OUT, stream_fn=device)
            finally:
                device.close()
        else:
            ext.run(args, study, OUT)
    else:
        from research.rebuild.extended_family_verify import verify
        verify()

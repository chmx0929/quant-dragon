"""Register/deduplicate sale paths for the complete regular-exit × risk grid."""
import hashlib
import pickle
import time

import numpy as np

from research.rebuild import exit_factorial as ex
from research.rebuild import exit_risk_factorial as risk
from research.rebuild import factorial_scan as scan
from research.rebuild import v7_ma_exit as ma

OUT = scan.OUT / "extended_core"


def prepare():
    begin = time.perf_counter()
    OUT.mkdir(parents=True, exist_ok=True)
    with ma.MARKET.open("rb") as f:
        market = pickle.load(f)
    grid = ex.ExitGrid(market=market)
    _, risk_day, risk_price = risk.risk_tables(grid, market)
    del market
    n = len(grid.days)
    rows = np.arange(len(grid.source))
    price = np.full((len(rows), n+1), np.nan)
    for day, px in zip(risk_day, risk_price):
        price[rows, day] = px
    for day, px in zip(grid.exit_day, grid.exit_px):
        known = price[rows, day]
        if np.any(np.isfinite(known) & (known != px)):
            raise ValueError("Same instrument/open has two prices")
        price[rows, day] = px
    regular = list(grid.specs)
    ordinary = np.array([grid._outcomes(name)[2] for name in regular], dtype=np.int16)
    risk_day = risk_day.astype(np.int16)
    classes = np.zeros((len(risk_day),len(ordinary)),np.int32)
    fingerprints, reps = {}, []
    for ri, row in enumerate(risk_day):
        for oi, day in enumerate(ordinary):
            # Matching the first signal is equivalent to taking the earlier of
            # two executable exits: pending sells retry on every eligible open.
            combined = np.minimum(day, row)
            key = hashlib.blake2b(combined, digest_size=16).digest()
            if key in fingerprints:
                ix = fingerprints[key]
                r,o = reps[ix]
                if not np.array_equal(combined, np.minimum(risk_day[r], ordinary[o])):
                    raise RuntimeError("Sale path digest collision")
            else:
                ix = fingerprints[key] = len(reps)
                reps.append((ri, oi))
            classes[ri,oi] = ix
    np.savez_compressed(OUT/"paths.npz", risk_days=risk_day, regular_days=ordinary, prices=price,
                        reps=reps, classes=classes, keys=[(r["d"],r["c"]) for r in grid.source],
                        entry_px=grid.entry_px, entry_days=grid.entry_days, marks=grid.mark_px)
    design = dict(days=grid.days, ordinary=regular, risks=risk.CONFIGS, cuts=grid.cuts.tolist(),
                  closed_fee_source=ma.digest(ma.BASE), entries=ma.digest(scan.entry.OUT/"manifest.json"),
                  market=ma.MARKET_SHA, panel=ma.digest(ma.panel_path()), tape=ma.digest(ma.TAPE),
                  paths_sha256=ma.digest(OUT/"paths.npz"), distinct_paths=len(reps), levels=risk.LEVELS,
                  selection=ma.f.read(scan.DESIGN)["selection"], elapsed_s=time.perf_counter()-begin)
    ma.f.save(OUT/"design.json",design)
    print(f"{classes.size} exits -> {len(reps)} unique executed/marked sale paths in {design['elapsed_s']:.1f}s", flush=True)


if __name__ == "__main__":
    prepare()

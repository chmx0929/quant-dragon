"""Verify 61 independent valuation snapshots. No new plans, schedule or Feishu writes."""

from __future__ import annotations

import argparse
from time import perf_counter, sleep

import numpy as np

from online.a21337 import provider as src
from . import valuation
from config import a21337 as cfg
from .data import ARTIFACTS, STORE, OUT, read, put


def run(fetch=False, delay=1.5, with_funds=False):
    cal = read(src.CACHE / "snapshot" / cfg.PREVIOUS_DAY / "calendar.json")
    sessions = cal["sessions"][-valuation.COUNT :]
    cache = ARTIFACTS / "check_feeds"
    pro = src.client() if fetch else None
    meta = {}
    codes = np.load(STORE / "codes.npy")
    matches = 0
    for i, day in enumerate(sessions):
        started = perf_counter()
        cap, key = valuation.load_day(pro, day, cache)
        meta[day] = key
        path = ARTIFACTS / "precision" / (day + ".npy")
        if path.exists():
            assert np.array_equal(
                np.load(path), cap.reindex(codes).values, equal_nan=True
            )
            matches += 1
        if i % 10 == 0:
            print(day, i + 1, len(cap), flush=True)
        if fetch and not with_funds:
            sleep(max(0.0, delay - perf_counter() + started))
    cap, actual = valuation.load(None, cal, cache, meta)
    assert meta == actual and len(cap) == 61
    put(
        OUT / "valuation_readiness.json",
        dict(day=cfg.PREVIOUS_DAY, files=actual, matched_to_second_pull=matches),
    )
    print("observed", len(cap), matches, flush=True)
    if with_funds:
        from . import funds
        from . import extra
        from engine import a21337_flow as live

        indices = [extra.C.index(k) for k in live.BASIC + live.FUNDS]
        signatures = {}
        for day in sessions[-20:]:
            started = perf_counter()
            frame, signatures[day] = funds.load_day(pro, day, cache, cap[day])
            with np.load(extra.PATH / (day + ".npz")) as z:
                expected = z["frame"][:, indices]
            fresh = frame.reindex(codes).to_numpy(np.float32)
            assert np.array_equal(expected, fresh, equal_nan=True), day
            print(day, len(frame), flush=True)
            if fetch:
                sleep(max(0.0, delay - perf_counter() + started))
        funds.load(None, cal, cache, cap, signatures)
        put(OUT / "funds_readiness.json", dict(day=cfg.PREVIOUS_DAY, files=signatures))


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--fetch", action="store_true")
    cli.add_argument("--funds", action="store_true")
    args = cli.parse_args()
    run(args.fetch, with_funds=args.funds)

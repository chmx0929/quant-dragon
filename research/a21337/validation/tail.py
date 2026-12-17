"""Recreate as-of risk masks for the eight additional sessions. No historical plan is published."""

from __future__ import annotations

from types import SimpleNamespace
import argparse

import numpy as np
import pandas as pd

from online.a21337 import provider as src
from .data import OUT, END, read, put
from ..common import TAPES


LAST = "20261216"
FOLDER = TAPES / "decisions/witness/history/anchors/accounts/extension/results" / LAST
ROOT = OUT / "extension"


def masks():
    from research.p01.business_grid.discovery import event_checks as ec, pool, strict

    with np.load(FOLDER / "bounds.npz", allow_pickle=False) as z:
        days, codes = z["days"].copy(), z["codes"].copy()
    with np.load(FOLDER / "risk.npz", allow_pickle=False) as z:
        close, morning = z["all"].copy(), z["morning"].copy()
    p = SimpleNamespace(
        days=days,
        col={c: i for i, c in enumerate(codes)},
        available=np.zeros_like(close),
    )
    more, early = ec.periods(p, ec.load("verified"), days=60, both=True)
    for file, mask in (("extra_close", more), ("extra_open", early)):
        cases = pd.read_csv(FOLDER / (file + ".csv"), dtype=str, keep_default_na=False)
        for r in cases.itertuples():
            if r.code in p.col:
                i = days.searchsorted(r.start)
                k = days.searchsorted(r.end) if r.end else len(days)
                mask[i:k, p.col[r.code]] = True
    close |= more
    morning |= early
    for item in pd.read_csv(FOLDER / "latest.csv", dtype=str).itertuples():
        j = p.col[item.ts_code]
        close[days >= pool.visible(item.ann_date, item.rec_time), j] = True
        morning[days >= strict.morning(item.ann_date, item.rec_time), j] = True
    summary = pd.read_csv(FOLDER / "effective_risks.csv", dtype={"day": str})
    for key, mask in (
        ("cut", close),
        ("open_excluded", morning),
        ("extra", more),
        ("before", early),
    ):
        assert np.array_equal(
            mask[days.searchsorted(summary.day)].sum(axis=1), summary[key]
        ), key
    ix = days.searchsorted(END)
    root = ROOT / "masks.npz"
    root.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        root, days=days[ix:], codes=codes, close=close[ix:], morning=morning[ix:]
    )
    return days[ix:], codes, close[ix:], morning[ix:]


def extra_history(fetch=False):
    cal = read(src.CACHE / "snapshot" / LAST / "calendar.json")
    days = cal["sessions"]
    begin = days.index(END) - 95
    pro = src.client() if fetch else None
    frames = {}
    for day in days[begin:]:
        where = (
            src.CACHE
            if (src.CACHE / "quotes" / (day + ".parquet")).exists()
            else ROOT / "cache"
        )
        if not fetch:
            assert (where / "quotes" / (day + ".parquet")).exists()
        frames[day] = src.quote(pro, day, cache=where)
    return cal, frames


def audit(fetch=False):
    from online.a21337 import model, risk
    from threadpoolctl import threadpool_limits
    from numba import set_num_threads

    set_num_threads(5)
    dates, codes, close, morning = masks()
    cal, frames = extra_history(fetch)
    master = pd.read_parquet(src.CACHE / "snapshot" / LAST / "master.parquet")
    observed = master.copy()
    # A later short name must not change ST eligibility. Use the historical daily status column.
    observed["name"] = observed.index
    stub = pd.DataFrame(dict(limit=["U"], limit_times=[1]))
    days = cal["sessions"]
    report = []
    with threadpool_limits(limits=4, user_api="blas"):
        for i, day in enumerate(dates):
            stamp = days.index(day)
            c = dict(
                day=day,
                sessions=days[: stamp + 1],
                previous=days[stamp - 1],
                next=days[stamp + 1] if day != LAST else cal["next"],
            )
            prices = {k: frames[k] for k in days[stamp - 95 : stamp + 1]}
            p = model.build(c, prices, observed, stub)
            check = p.valid & np.isin(p.codes, codes)
            assert np.array_equal(check, p.valid)
            good = p.valid & ~np.isin(p.codes, codes[close[i]])
            item = dict(
                day=day,
                listed=len(p.codes),
                valid=int(p.valid.sum()),
                eligible=int(good.sum()),
            )
            if day == LAST:
                feed = read(src.CACHE / "snapshot" / LAST / "risk.json")
                new = risk.screen(feed)["blocked"]
                cur = p.valid & ~np.isin(p.codes, list(new))
                item.update(online=int(cur.sum()), changed=int(np.sum(cur != good)))
            report.append(item)
    put(ROOT / "coverage.json", report)
    print(report, flush=True)


if __name__ == "__main__":
    arg = argparse.ArgumentParser()
    arg.add_argument("--collect", action="store_true")
    arg.add_argument("--risk-only", action="store_true")
    opt = arg.parse_args()
    if opt.risk_only:
        print(masks()[0], flush=True)
    else:
        audit(opt.collect)

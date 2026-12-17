"""Extend calendar-dependent guardrails across both historical source boundaries."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .data import STORE, put, digest, read, END
from online.a21337 import provider as src


def build_masks(days, codes, announcements, next_day):
    """A known unlock blocks the intended buy day plus its next 30 calendar days.

    Publication on the signal date first cancels a buy in the morning. No replacement.
    """
    dates = np.r_[days, np.array([next_day], dtype=days.dtype)]
    assert dates[-1] > dates[-2] and (dates[1:] > dates[:-1]).all()
    close = np.zeros((len(days), len(codes)), np.bool_)
    pre = np.zeros_like(close)
    events = announcements
    q = events[events.ts_code.isin(codes) & events.ann_date.le(days[-1]) & events.float_date.ge(days[0])]
    items = q.groupby(["ts_code", "float_date"], as_index=False).ann_date.min()
    for r in items.itertuples(index=False):
        j = int(codes.searchsorted(r.ts_code))
        start = int(dates.searchsorted(src.add(r.float_date, -30)))
        end = int(dates.searchsorted(r.float_date, side="right"))
        shown = int(dates.searchsorted(r.ann_date, side="right"))
        pre[max(shown, start) : end, j] = True
        close[max(shown, start - 1, 0) : max(end - 1, 0), j] = True
    assert not (close[:-1] & ~pre[1:]).any()
    return close, pre


def make():
    from research.p01.business_grid.discovery import pool, prior_input
    from research.p01.business_grid import risk_view
    from ..common import SRC

    ext = SRC / "discovery/reviewed/gross/strict/forward/20261216/source/share_float"
    paths = [
        prior_input.DIR / "releases.parquet",
        pool.SOURCE / "float.parquet",
        *sorted(ext.glob("*.parquet")),
    ]
    events = pd.concat(
        [
            *[pd.read_parquet(fn, columns=["ts_code", "float_date", "ann_date"]) for fn in paths],
            pd.DataFrame(risk_view.snapshot()[0]),
        ],
        ignore_index=True,
    )
    d = np.load(STORE / "days.npy")
    codes = np.load(STORE / "codes.npy")
    dates = read(src.CACHE / "snapshot/20261216/calendar.json")["sessions"]
    nxt = dates[dates.index(END) + 1]
    close, morning = build_masks(d, codes, events, nxt)
    allowed = np.load(STORE / "allowed.npy", mmap_mode="r")
    eligible = np.load(STORE / "eligible.npy", mmap_mode="r")
    active = np.load(STORE / "valid.npy", mmap_mode="r")
    both = eligible[:-1] & allowed[1:] & morning[1:]
    log = dict(calendar=digest(STORE / "days.npy"), codes=digest(STORE / "codes.npy"), next_session=nxt)
    for key, mask in (
        ("signal", close & eligible),
        ("morning", morning & allowed & active),
        ("potential", both),
    ):
        i, j = np.nonzero(mask)
        log[key] = dict(
            n=len(i),
            dates={str(k): int(v) for k, v in zip(*np.unique(d[i], return_counts=True))},
            rows=[[str(d[t]), str(codes[c])] for t, c in zip(i[:12], j[:12])],
        )
    path = STORE / "continuity.npz"
    np.savez_compressed(path, close=close, morning=morning)
    log["checksum"] = digest(path)
    put(STORE / "continuity.json", log)
    print({k: (v["n"], list(v["dates"])[:8]) for k, v in log.items() if isinstance(v, dict)}, flush=True)


if __name__ == "__main__":
    make()

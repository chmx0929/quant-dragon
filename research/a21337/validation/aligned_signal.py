"""Harmonise the alias days for the 2017–2026 execution review. Original search data stay frozen."""

from __future__ import annotations

from copy import copy
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import set_num_threads

from engine.v7_limits import halted_at
from online.a21337 import risk
from . import (
    alias_feed,
    aligned,
    exact_inputs as exact,
    older_parity as older,
    identity,
)
from .data import put, read, digest, cents

ROOT = identity.ROOT
START = "20170101"
STOP = "20200101"
FIELDS = (
    "valid",
    "eligible",
    "allowed",
    "buy",
    "sale",
    "executable",
    "ref",
    "ceil",
    "floor",
    "auction",
    "references",
)
MK = ["above20", "advance", "market_vol"]


def reports():
    aligned.check()
    file = ROOT / "market.csv"
    assert read(ROOT / "national.json")["sha"] == digest(file)
    return pd.read_csv(file, dtype={"day": str}, float_precision="round_trip")


def unified(old, new, key):
    pair = pd.concat(
        [alias_feed.table(sym, key) for sym in (old, new)], ignore_index=True
    )
    if key in {"stk_limit", "stk_auction_o"}:
        if key == "stk_limit":
            dupl = pair.loc[pair.duplicated("trade_date", keep=False)]
            if len(dupl):
                assert (
                    (
                        dupl.groupby("trade_date")[
                            ["pre_close", "up_limit", "down_limit"]
                        ].nunique()
                        <= 1
                    )
                    .all()
                    .all()
                )
        return pair.drop_duplicates("trade_date").set_index("trade_date").sort_index()
    return pair


def mask_sources(p, dates):
    for old, new, d, _ in identity.CHANGES:
        j = p.col[new]
        status = unified(old, new, "stock_st")
        assert status.empty
        halt = unified(old, new, "suspend_d").fillna("")
        ev = halt.loc[halt.suspend_type.eq("S") & halt.trade_date.isin(dates)]
        ev = ev[ev.suspend_timing.apply(lambda t: halted_at([t], "09:30"))]
        p.halted[np.isin(dates, ev.trade_date), j] = True
        releases = unified(old, new, "share_float")
        assert not releases.float_date.ge(START).any()
        news = unified(old, new, "news")
        for row in news.itertuples():
            title = risk.live_category(row.title)
            assert title != "case" and not (
                title == "unlock" and row.ann_date >= "20161101"
            ), row.title


def shifts(a, y, p, dates, q, ix):
    """Rebuild executable masks only for aliases whose at-time references were lost."""
    out = {}
    for old, new, d, _ in identity.CHANGES:
        k = p.col[new]
        j = int(a.codes.searchsorted(new))
        assert a.codes[j] == new
        book = unified(old, new, "stk_limit").reindex(dates)
        auction = unified(old, new, "stk_auction_o").reindex(dates)
        correct = cents(q.pre_close[:, k])
        floor, upper, reference = [
            cents(book[v].to_numpy()) for v in ["down_limit", "up_limit", "pre_close"]
        ]
        official = (
            (reference == correct) & (correct > floor) & (upper > correct) & (floor > 0)
        )
        right = (
            (a.open[ix, j] == cents(auction.open.to_numpy()))
            & (auction.vol.to_numpy() > 0)
            & (auction.amount.to_numpy() > 0)
        )
        eligible = y.valid[:, k]
        till = dates < d
        limit = (
            eligible & official & (a.open[ix, j] >= floor) & (a.open[ix, j] <= upper)
        )
        if np.any(eligible[till] & ~a.valid[ix[till], j]):
            assert new == "001914.SZ"
            assert np.all(eligible[till] == (a.open[ix[till], j] > 0)), new
        # Beyond the change date the original masks and references remain authoritative.
        at = ix[till]
        active = limit[till]
        additions = eligible[till] & ~a.valid[at, j]
        allowed = active & (a.allowed[at, j] | additions)
        out[new] = dict(
            time=at,
            index=j,
            valid=eligible[till],
            eligible=(a.eligible[at, j] | additions) & eligible[till],
            allowed=allowed,
            executable=active,
            auction=right[till],
            references=official[till],
            ref=correct[till],
            ceil=upper[till],
            floor=floor[till],
            buy=allowed & (a.open[at, j] < upper[till]),
            sale=active & (a.open[at, j] > floor[till]),
        )
    return out


def make():
    from . import verified_orders as v

    set_num_threads(6)
    a = v.original()
    stamp = reports()
    assert np.array_equal(a.days, stamp.day)
    with aligned.canonical():
        p, days, codes, q = older.sources()
    mask_sources(p, days)
    with patch.object(older, "OUT", ROOT):
        result, s, _, _ = older.reconstruct(p, days, codes, q)
    loc = a.codes.searchsorted(codes)
    d = days[s:]
    ix = a.days.searchsorted(d)
    assert np.array_equal(a.codes[loc], codes) and np.array_equal(a.days[ix], d)
    previous = a.valid[np.ix_(ix, loc)]
    rebuilt = result.valid[s:]
    mismatch = previous != rebuilt
    changed = set(codes[mismatch.any(axis=0)])
    assert changed <= {r[1] for r in identity.CHANGES}, changed
    changes = []
    for t, u in enumerate(ix, s):
        additions = rebuilt[t - s] & ~previous[t - s]
        changes.append(exact.differences(a, u, loc, result.features[t]))
        if additions.any():
            pos = loc[additions]
            alt = exact.COLUMNS
            values = a.features[u, pos][:, alt]
            new = result.features[t, additions][:, alt]
            jj, kk = np.where(~((values == new) | (np.isnan(values) & np.isnan(new))))
            changes.append(
                np.column_stack(
                    (np.full(len(jj), u), pos[jj], alt[kk], values[jj, kk], new[jj, kk])
                )
            )
    xy = np.vstack(changes)
    for k in ("pre_close",):
        setattr(q, k, getattr(q, k)[s:])
    result.valid = rebuilt
    updates = shifts(a, result, p, d, q, ix)
    data = dict(
        changes=xy, interval=ix, market=result.market.iloc[s:][MK].to_numpy(float)
    )
    for code, stats in updates.items():
        data.update({code + "_" + k: v for k, v in stats.items()})
    path = ROOT / "adjustments.npz"
    np.savez_compressed(path, **data)
    meta = dict(
        names=sorted(changed),
        new_valid=int((rebuilt & ~previous).sum()),
        excluded=int((~rebuilt & previous).sum()),
        values=len(xy),
        sha=digest(path),
        national=digest(ROOT / "market.csv"),
    )
    put(ROOT / "adjustments.json", meta)
    print(meta, flush=True)
    revised = apply(a)
    assert np.array_equal(revised.valid[np.ix_(ix, loc)], rebuilt)
    before = v.fixed(a)
    after = v.fixed(revised)
    changed = (before[0] != after[0]).reshape(-1)
    how = np.flatnonzero(changed)
    print(
        "signals",
        list(a.days[how])[:12],
        "gate",
        (before[1] != after[1]).sum(),
        flush=True,
    )
    put(
        ROOT / "signals.json",
        dict(
            gate=list(a.days[(before[1] != after[1]).reshape(-1)]),
            branch=list(a.days[before[3] != after[3]]),
            rank=list(a.days[how]),
            active_aliases=[
                str(a.days[t])
                for t, j in enumerate(after[0][0, :, 0])
                if j >= 0 and identity.exchange_id(a.codes[j], a.days[t]) != a.codes[j]
            ],
        ),
    )


def apply(a):
    adjusted = copy(a)
    stamp = reports()
    assert np.array_equal(a.days, stamp.day)
    path = ROOT / "adjustments.npz"
    info = read(ROOT / "adjustments.json")
    assert info["sha"] == digest(path) and info["national"] == digest(
        ROOT / "market.csv"
    )
    adjusted.features = a.features.copy()
    adjusted.market = a.market.copy()
    adjusted.market["score"] = stamp.score.to_numpy()
    adjusted.market["count"] = stamp["count"].to_numpy()
    for field in FIELDS:
        setattr(adjusted, field, getattr(a, field).copy())
    with np.load(path) as data:
        changes = data["changes"]
        t, j, k = changes[:, :3].astype(int).T
        assert np.array_equal(a.features[t, j, k], changes[:, 3], equal_nan=True)
        adjusted.features[t, j, k] = changes[:, 4]
        adjusted.market.loc[adjusted.market.index[data["interval"]], MK] = data[
            "market"
        ]
        for _, name, _, _ in identity.CHANGES:
            off = int(data[name + "_index"].item())
            assert a.codes[off] == name
            for field in FIELDS:
                getattr(adjusted, field)[data[name + "_time"], off] = data[
                    name + "_" + field
                ]
    return adjusted


if __name__ == "__main__":
    make()

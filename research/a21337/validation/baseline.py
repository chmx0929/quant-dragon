"""Review the existing stock-selection signals under executable orders. No refitting."""

from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from . import (
    evidence as ev,
    execution as ex,
    incumbent,
    intraday,
    ladder,
    lock,
    minutes,
    offers,
    reconcile,
)
from .data import END, OUT, read, put, tape, digest
from ..tuned2026 import model

ROOT = OUT / "baseline"
SALE = [0, 0, 0, 0]
START = "20180101"
OFFICIAL = "20200101"
COMMON = "20220101"
RECENT = "20240101"
RANGES = [
    (START, "20191231"),
    (OFFICIAL, "20211231"),
    (START, END),
    (OFFICIAL, END),
    (COMMON, END),
    (RECENT, END),
]


def history(a, derived=False):
    from research.p01.business_grid.discovery import breadth, external_prices

    path = breadth.DIR / "daily.csv"
    assert digest(path) == read(breadth.DIR / "summary.json")["sha"]
    first = pd.read_csv(path, dtype={"day": str})
    last = pd.read_csv(external_prices.DIR / "state.csv", dtype={"day": str})
    assert (first.loc[first.day.ge(OFFICIAL), "source"] == "limit_list_d").all()
    assert (first.loc[first.day.lt(OFFICIAL), "source"] == "daily").all()
    for key in ["score", "count"]:
        assert (last[key] == last["external_" + key]).all()
        if derived:
            first[key] = first["derived_" + key]
        else:
            known = first.day.ge(OFFICIAL)
            assert (first.loc[known, key] == first.loc[known, "official_" + key]).all()
        assert np.array_equal(a.market.iloc[len(first) :][key], last[key])
    m = pd.concat([first, last], ignore_index=True)
    assert np.array_equal(a.days, m.day)
    q = a.market.copy()
    q[["score", "count"]] = m[["score", "count"]]
    return q


def inputs(a, derived=False, check=True):
    frame = history(a, derived)
    n = a.n
    ranks = np.full((1, n, 1), -1, np.int16)
    signal = np.zeros((1, n), bool)
    which = np.zeros(n, np.int32)
    cnt = np.zeros(n, np.int32)
    config = np.broadcast_to(np.array([0, 0, 1, 0, 1, 0, 0, 0, 0, 10000], np.int32), (1, n, 10)).copy()
    for t in range(int(a.days.searchsorted(START)), n):
        row = frame.iloc[t]
        leg, active = model.branch(
            dict(
                above20=float(row.above20),
                advance=float(row.advance),
                market_vol=float(row.market_vol),
                sentiment=int(row.score),
                limit_up=int(row["count"]),
            )
        )
        signal[0, t] = active
        which[t] = leg.buy
        config[0, t, 4:6] = (leg.hold, leg.trail)
        if active:
            j, _, counts = model.rank(a.features[t], a.eligible[t], leg)
            cnt[t] = counts["technical"]
            ranks[0, t, 0] = j
    if check:
        previous = incumbent.inputs(a)
        s = a.days.searchsorted(COMMON)
        for x, y in zip((ranks, signal, config), previous):
            assert np.array_equal(x[:, s:], y[:, s:])
    return ranks, signal, config, which, cnt


def run(a, signal, start, end=END, mode=ex.RANGE):
    st, logs, rows = ladder.run(a, *signal[:3], start, end, mode, True, SALE)
    dates = a.days[(a.days >= start) & (a.days <= end)]
    df = ev.frame(dates, logs)
    assert st[0] == df.closed.sum() and abs(st[5] - df.nav.iloc[-1]) < 1.0e-8
    return df, rows


def destination(start, end):
    return ROOT / (start + "_" + end)


def archive(a, signal, start, end):
    path = destination(start, end)
    path.mkdir(exist_ok=True, parents=True)
    df, rows = run(a, signal, start, end)
    q = ev.ledger(a, rows, dict(ask=SALE))
    q["branch"] = signal[3][rows[:, 0].astype(int)]
    q["choices"] = signal[4][rows[:, 0].astype(int)]
    q.to_csv(path / "orders.csv", index=False)
    df.to_csv(path / "daily.csv", index=False)
    record = ev.summarize_path(df)
    record["trades"] = ev.trading(q, df)
    record["branch"] = {}
    for leg, group in q[q.exit.ne("")].groupby("branch"):
        gain = group.gain.to_numpy()
        record["branch"][str(leg)] = dict(
            n=len(group), wins=int((gain > 1e-11).sum()), gain=float(np.prod(1 + gain) - 1)
        )
    record["proof"] = reconcile.replay(
        a, signal[0], signal[1], signal[2], start, end, offer=SALE, mode=ex.RANGE
    )
    if start in (COMMON, RECENT) and end == END:
        earlier = read(ev.DEST / "comparison" / start / "report.json")["range"]
        assert record["total"] == earlier["total"]
    put(path / "report.json", record)
    print(
        start,
        end,
        {k: round(record["total"][k], 4) for k in ("n", "rate", "gain", "dd")},
        {k: round(v["gain"], 3) for k, v in record["annual"].items()},
        flush=True,
    )


def execute():
    lock.verified()
    a = offers.proxy(tape(END), earlier=True)
    signal = inputs(a)
    for start, end in RANGES:
        archive(a, signal, start, end)
    derived = inputs(a, True)
    df, _ = run(a, derived, OFFICIAL, "20211231")
    put(ROOT / "derived_only.json", ev.summarize_path(df))


def minute(start, end, fetch, delay):
    a = offers.proxy(tape(END), earlier=True)
    signal = inputs(a)
    df, orders = run(a, signal, start, end)
    path = destination(start, end)
    assert end == END
    if fetch:
        minutes.gather(a, minutes.needed(a, orders), path, delay)
    manifest = read(path / "minutes.json")["hashes"]
    intraday.valuation(a, df, orders, dict(ask=SALE), path, manifest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--minute", action="store_true")
    cli.add_argument("--fetch", action="store_true")
    cli.add_argument("--start", default=COMMON)
    cli.add_argument("--delay", type=float, default=1.0)
    args = cli.parse_args()
    if args.minute:
        minute(args.start, END, args.fetch, args.delay)
    else:
        execute()

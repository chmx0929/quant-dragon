"""Counterfactual clock checks. Each suffix is dropped before running the account engine.

The execution-prefix test conditions on frozen signals. An independent formation
test rebuilds peer graphs with contemporaneous listings and perturbed day-T prices.
Neither test can reconstruct vendor revisions or guarantee historical publication times.
"""

from __future__ import annotations

import argparse
from time import monotonic

import numpy as np
import pandas as pd
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from config import a21337 as cfg
from online.a21337 import model
from . import baseline, independent, ladder, settled, verified_orders, execution as ex
from .data import END, put, digest


def prefix(early, mode):
    a, s, starts, end, root, _, _ = settled.context(early)
    a = verified_orders.prices(a, mode == "direct_only")
    start = min(starts)
    dates, _, lo, hi = ex.period(a, start, end)
    full = ladder.run(a, *s[:3], start, end, ex.RANGE, True, baseline.SALE)
    _, nav, all_orders = full
    reference = pd.read_csv(root / mode / (start + "_" + end) / "daily.csv")
    np.testing.assert_allclose(nav[:, 0], reference.nav, rtol=1e-11, atol=1e-12)
    calls = 0
    compared = 0
    quotes = ex.quotes(a)
    offers = np.array(baseline.SALE, dtype=np.int32).reshape(-1)
    assert offers.shape == (4,)
    # Contiguous-prefix views have no future indices. Run with NUMBA_BOUNDSCHECK=1
    # so an out-of-range read cannot silently see the parent memory buffer.
    for n in range(lo + 1, hi + 1):
        subset = ex.Quotes(*[v[:n] for v in quotes[:-1]], min(n, quotes.exact))
        _, history, trades = ladder._path(
            subset,
            s[0][:, :n],
            s[1][:, :n],
            s[2][0, :n],
            dates[:n],
            int(dates[n - 1]) + 1,
            lo,
            n,
            ex.RANGE,
            True,
            offers,
        )
        assert np.array_equal(history, nav[: n - lo]), (
            mode,
            start,
            n,
            "NAV, quantities or signals",
        )
        expected = all_orders[all_orders[:, 1] < n].copy()
        expected[expected[:, 8] >= n, 8:10] = 0
        expected[expected[:, 10] >= n, 10:12] = 0
        if not np.array_equal(trades, expected):
            raise AssertionError(
                (mode, start, n, "execution", trades[-1:], expected[-1:])
            )
        calls += 1
        compared += len(history)
    return dict(
        begin=str(a.days[lo]),
        end=end,
        mode=mode,
        prefixes=calls,
        account_rows=compared,
        orders=len(all_orders),
        source=digest(root / mode / (start + "_" + end) / "daily.csv"),
    )


def formation(limit=None):
    get, _ = independent.raw_source(END)
    dates = set()
    for mode in ("matched", "direct_only"):
        for path in (settled.ROOT / mode).glob("????????_????????/orders.csv"):
            rows = pd.read_csv(path, dtype={"signal": str})
            dates.update(row for row in rows.signal if row >= "20220101")
    results = []
    started = monotonic()
    for day in sorted(dates)[:limit]:
        cal, raw, master, stub = get(day)
        assert (
            cal["sessions"][-1] == day
            and max(raw) == day
            and len(raw) == cfg.HISTORY_DAYS
        )
        original = model.build(cal, raw, master, stub)
        current = master.loc[master.list_date <= day].copy()
        current.loc[current.delist_date > day, "delist_date"] = ""
        current["name"] = current.index
        now = model.build(cal, raw, current, stub)
        old = np.flatnonzero(original.valid)
        ix = np.flatnonzero(now.valid)
        assert np.array_equal(original.codes[old], now.codes[ix])
        assert original.market == now.market, (day, original.market, now.market)
        assert model.branch(original.market) == model.branch(now.market)
        for leg in cfg.BRANCHES.values():
            j, score, count = model.rank(original.features, original.valid, leg)
            k, actual, recount = model.rank(now.features, now.valid, leg)
            assert (original.codes[j] if j >= 0 else None) == (
                now.codes[k] if k >= 0 else None
            )
            assert count == recount and (
                j < 0 or np.isclose(score, actual, atol=1.0e-8)
            )
        reference = original.members[old]
        trimmed = now.members[ix]
        a = np.where(reference >= 0, original.codes[reference], "")
        b = np.where(trimmed >= 0, now.codes[trimmed], "")
        assert np.array_equal(a, b), (day, "future master")
        # Draw a deliberately different close within each day's high/low range.
        # Market and stock signals may change. The lagged graph must not.
        changed = raw[day].copy()
        changed["close"] = np.where(
            np.arange(len(changed)) % 2, changed.high, changed.low
        )
        changed["pct_chg"] = (changed.close / changed.pre_close - 1) * 100.0
        changed["amount"] = changed.amount * 1.7
        alternate = model.build(cal, {**raw, day: changed}, current, stub)
        assert np.array_equal(now.members, alternate.members), (day, "T graph")
        diff = np.abs(now.features[ix, 0] - alternate.features[ix, 0])
        assert np.count_nonzero(diff > 0.01) > len(ix) // 3
        results.append(
            dict(
                day=day,
                valid=len(ix),
                unlisted=len(master) - len(current),
                future_delisting=int((master.delist_date > day).sum()),
                perturbed=int((diff > 0.01).sum()),
                peers=int((trimmed >= 0).sum()),
            )
        )
        if len(results) % 10 == 0 or len(results) == 1:
            print(
                "peer",
                day,
                len(results),
                len(dates),
                round(monotonic() - started, 1),
                flush=True,
            )
    if limit is None:
        dest = settled.ROOT / "formation.csv"
        pd.DataFrame(results).to_csv(dest, index=False)
        s = pd.DataFrame(results).sum(numeric_only=True).to_dict()
        put(
            settled.ROOT / "formation.json",
            dict(days=len(results), source=digest(dest), **s),
        )
    print(len(results), len(dates), flush=True)


if __name__ == "__main__":
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("--formation", action="store_true")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    set_num_threads(min(6, int(os.environ.get("NUMBA_NUM_THREADS", "6"))))
    if args.formation:
        with threadpool_limits(limits=3, user_api="blas"):
            formation(args.limit)
    else:
        assert os.environ.get("NUMBA_BOUNDSCHECK") == "1"
        data = []
        for early in (False, True):
            for name in ("matched", "direct_only"):
                result = prefix(early, name)
                data.append(result)
                print(result, flush=True)
        put(settled.ROOT / "prefixes.json", data)

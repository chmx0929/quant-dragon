"""Independently rebuild pre-2022 scores with 96-session snapshots and dated suspension anchors.

Only in this isolated study, record the 2,300-name *current-market* completeness
alarm instead of applying it to a much smaller historical exchange. Also record
any missing daily quotes lacking a suspension flag, when an independent
symbol-range query confirmed the absence of the price before its first return.
No replacement price, trade, status or halt is imputed. Track both exceptions.
"""

from __future__ import annotations

import argparse
from functools import lru_cache
from time import perf_counter
from unittest.mock import patch

import numpy as np
import pandas as pd
from numba import set_num_threads
from threadpoolctl import threadpool_limits

from config import a21337 as cfg
from online.a21337 import model, provider as src

from . import (
    aligned,
    aligned_signal,
    anchor_history,
    distant_panel as old,
    distant_risk,
    older_parity,
    settled,
)
from .data import digest, put

COLUMNS = "open high low close pre_close amount pct_chg adj_factor up_limit down_limit".split()


def raw_panel(a, early):
    if early:
        master = pd.read_csv(
            old.HOME / "universe.csv",
            index_col="code",
            dtype=str,
            keep_default_na=False,
        )
        days = a.days
        assert np.array_equal(master.index, a.codes)
        by_date, special, stops = distant_risk.population(days, master)
        assert np.array_equal(a.special, special) and np.array_equal(a.halted, stops)
        q, market = old.load(days, master, by_date)
        assert np.array_equal(market.score, a.market.score)
        assert np.array_equal(market["count"], a.market["count"])
        start = "20110101"
    else:
        from research.p01.business_grid.discovery import prior_input as data

        pop, days, codes, q = older_parity.sources()
        aligned_signal.mask_sources(pop, days)
        raw = data.rd.read(data.v7_universe.CACHE)["stocks"]
        master = pd.DataFrame(
            [raw[k][1:] for k in codes],
            index=codes,
            columns=["list_date", "delist_date"],
        ).fillna("")
        special = ~pop.valid
        stops = pop.halted
        start = "20170101"
    master["name"] = master.index
    return days, master, q, special, stops, start


def prepare(a, early, extend):
    # The name on a historical order is the exchange code in effect on that day.
    # Only the normalized time-series key is used internally for returns and ranks.
    with aligned.canonical():
        days, master, q, special, stops, start = raw_panel(a, early)
    # Each cell is the most recent real trade up to that row, with no backfill.
    seen = np.maximum.accumulate(
        np.where(np.isfinite(q.close), np.arange(len(days))[:, None], -1), axis=0
    )
    stub = pd.DataFrame(dict(limit=["U"], limit_times=[1]))
    prior_quotes = anchor_history.load(str(days[0])) if extend else {}
    listed = days.searchsorted(master.list_date.to_numpy())
    ended = master.delist_date.to_numpy()
    preceding = master.index.isin(prior_quotes)

    @lru_cache(maxsize=96)
    def frame(i):
        return pd.DataFrame(
            dict(
                day=days[i],
                st=special[i],
                halted=stops[i],
                **{k: getattr(q, k)[i] for k in COLUMNS},
            ),
            index=master.index,
        )

    def dated(i):
        day = str(days[i])
        lo = i + 1 - cfg.HISTORY_DAYS
        assert lo > 0
        until = days.searchsorted(src.add(day, -365))
        cal = dict(day=day, sessions=days[until : i + 1].tolist())
        assert len(cal["sessions"]) >= cfg.HISTORY_DAYS + cfg.LISTED_MIN_DAYS
        visible = (master.list_date <= day) & (
            (master.delist_date == "") | (master.delist_date > src.add(day, -210))
        )
        date_only = master.loc[visible].copy()
        date_only.loc[date_only.delist_date > day, "delist_date"] = ""
        raw = {str(days[n]): frame(n) for n in range(lo, i + 1)}
        rows = {}
        missing = extra = 0
        unknown = (
            ~np.isfinite(q.close[i])
            & ~special[i]
            & ~stops[i]
            & (listed + cfg.LISTED_MIN_DAYS <= i)
            & ((ended == "") | (ended > day))
            & visible.to_numpy()
        )
        if extend and unknown.any():
            assert early and np.all(preceding[unknown]) and (seen[i, unknown] < 0).all()
        unavailable = int(unknown.sum()) if extend else 0
        # Use precisely the production trigger, without searching forward to a date of resumption.
        needs = (
            visible
            & (master.list_date < days[lo])
            & ((master.delist_date == "") | (master.delist_date > days[i - 41]))
        ).to_numpy()
        needs &= seen[i - 41] < lo
        for j in np.flatnonzero(needs):
            prev = int(seen[lo - 1, j])
            symbol = str(master.index[j])
            if prev < 0:
                if symbol in prior_quotes:
                    extra += 1
                    rows[symbol] = dict(before=str(days[lo]), **prior_quotes[symbol])
                else:
                    missing += 1
                continue
            assert days[prev] < days[lo]
            rows[symbol] = dict(
                code=symbol,
                before=str(days[lo]),
                last_trade=str(days[prev]),
                close=q.close[prev, j],
                adj_factor=q.adj_factor[prev, j],
            )
        return cal, raw, date_only, stub, rows, missing, extra, unavailable

    return days, int(days.searchsorted(start)), dated


def evaluate(panel, a, s, t, row):
    ix = a.codes.searchsorted(panel.codes)
    assert np.array_equal(a.codes[ix], panel.codes)
    row["valid_difference"] = int(
        np.sum(panel.valid != a.valid[t, ix]) + a.valid[t].sum() - a.valid[t, ix].sum()
    )
    market = a.market.iloc[t]
    delta = max(
        abs(panel.market[k] - float(market[k]))
        for k in ("market_vol", "above20", "advance")
    )
    leg, gate = model.branch(
        {
            **panel.market,
            "sentiment": int(market.score),
            "limit_up": int(market["count"]),
        }
    )
    row.update(
        base=int(panel.valid.sum()),
        eligible=int(a.eligible[t].sum()),
        delta=delta,
        gate_difference=int(leg.buy != s[3][t] or gate != s[1][0, t]),
    )
    for choice in cfg.BRANCHES.values():
        j, actual, counts = model.rank(
            panel.features, a.eligible[t, ix] & panel.valid, choice
        )
        k, saved, other = model.rank(a.features[t], a.eligible[t], choice)
        tag = str(choice.buy)
        same = (panel.codes[j] if j >= 0 else None) == (a.codes[k] if k >= 0 else None)
        row["pick_" + tag] = int(not same)
        row["funnel_" + tag] = int(counts != other)
        row["score_" + tag] = int(
            same and j >= 0 and not np.isclose(actual, saved, rtol=1e-8, atol=1e-8)
        )
        if choice == leg:
            row["signal_change"] = int(
                (int(ix[j]) if j >= 0 and gate else -1) != s[0][0, t, 0]
            )


def run(early=False, limit=0, extend=False, corrected=False):
    start = perf_counter()
    set_num_threads(5)
    assert not corrected or (early and extend)
    a, s, _, _, root = settled.context(early, initial=not corrected)[:5]
    days, first, dated = prepare(a, early, extend)
    print("source", days[first], days[-1], len(days) - first, flush=True)
    records = []
    for i in range(first, min(len(days), first + limit) if limit else len(days)):
        cal, raw, master, stub, rows, missing, extra, unavailable = dated(i)
        t = int(a.days.searchsorted(cal["day"]))
        assert a.days[t] == cal["day"]
        row = dict(
            day=cal["day"],
            anchors=len(rows),
            missing=missing,
            coverage=0,
            prior_file=extra,
            no_quote=unavailable,
            missing_date=int(unavailable > 0),
            intended=int(s[0][0, t, 0] >= 0),
            error="",
        )

        def historical(test, message):
            if message == "主板有效报价覆盖不足":
                row["coverage"] = int(not test)
                return
            if unavailable and message == "主板有未解释的当日缺价，需复核停牌":
                # The stock has no price and cannot enter the rank or today's return.
                assert not test
                return
            src.check(test, message)

        try:
            with patch.object(model, "check", historical):
                panel = model.build(cal, raw, master, stub, anchors=rows)
            evaluate(panel, a, s, t, row)
        except src.InputError as exc:
            row["error"] = str(exc)
        records.append(row)
        if len(records) == 1 or len(records) % 100 == 0:
            print(
                row["day"],
                len(records),
                sum(bool(r["error"]) for r in records),
                row["error"],
                round(perf_counter() - start, 1),
                flush=True,
            )
    out = pd.DataFrame(records)
    if limit:
        print(out.head(4).to_string(index=False))
        return
    name = (
        "final_clock" if corrected else "restored_clock" if extend else "vintage_clock"
    )
    path = root / (name + ".csv")
    out.to_csv(path, index=False)
    complete = out[out.error.eq("")]
    summary = dict(
        fingerprint=cfg.FINGERPRINT,
        begin=out.day.min(),
        end=out.day.max(),
        days=len(out),
        compared=len(complete) * 2,
        failures=out.loc[out.error.ne(""), "error"].value_counts().to_dict(),
        failed_signals=int(out.loc[out.error.ne(""), "intended"].sum()),
        totals={
            k: int(out[k].sum()) for k in out if k not in ("error", "delta", "day")
        },
        max_delta=float(complete.delta.max()) if len(complete) else None,
        source=digest(path),
    )
    put(root / (name + ".json"), summary)
    print(summary, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--earlier", action="store_true")
    parser.add_argument("--extend", action="store_true")
    parser.add_argument("--corrected", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    with threadpool_limits(limits=3, user_api="blas"):
        run(args.earlier, args.limit, args.extend, args.corrected)

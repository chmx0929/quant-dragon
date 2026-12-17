"""Post-selection opening-price sensitivity using the first positive minute.

The original limit, side and strict-through decision are immutable. Only after
an order actually crosses the opening print do we change the assumed clearing
price. Never use minute evidence to approve, choose, cancel or shuffle orders.
"""

from __future__ import annotations

import argparse
from collections import Counter
from functools import lru_cache

import numpy as np
import pandas as pd

from config import a21337 as cfg
from online.a21337 import portfolio as pf

from . import (
    baseline,
    evidence,
    execution,
    minutes,
    order_sources,
    reconcile,
    verified_orders,
)
from .data import digest, read, put

DIRECT = "20250116"


def load_bar(a, t, j, manifest):
    code, day = str(a.codes[j]), str(a.days[t])
    path = minutes.path(code, day)
    key = code + "_" + day
    if key not in manifest:
        return None, "missing"
    assert digest(path) == manifest[key]
    with np.load(path) as z:
        assert z["code"].item() == code and z["day"].item() == day
        have = z["volume"] > 0
        px = z["ohlc"][have]
        clock = z["minute"][have]
    if not len(px) or clock[0] != 930 or not np.all(np.diff(clock) > 0):
        return None, "clock"
    raw = tuple(map(int, (px[0, 0], px[:, 1].max(), px[:, 2].min(), px[-1, 3])))
    close = round(float(a.features[t, j, 8]) * 100)
    if raw != (a.open[t, j], a.high[t, j], a.low[t, j], close):
        return None, "mismatch"
    return tuple(map(int, px[0])), "single" if px[0, 1] == px[0, 2] else "multiple"


def price_context(tick, t, j, day, request, buying, mode, bar, counts, changes):
    if day >= DIRECT:
        return
    if mode != "proxy":
        tick["auction"] = False
    if not request or not tick["traded"]:
        return
    limit = request.get("limit_fen")
    if limit is None:
        return
    opening = tick["open"]
    if not (opening < limit if buying else opening > limit):
        return
    # The opening itself strictly crossed. The day low (buy), or day high
    # (sale), determines eligibility and must never change during this stress.
    first, status = bar(t, j)
    counts[status] += 1
    order_limit = min if buying else max
    key = "high" if buying else "low"
    worst = order_limit(limit, tick[key])
    before = opening if tick["auction"] else worst
    if first and (mode == "minute" or (mode == "single" and status == "single")):
        tick[key] = first[1 if buying else 2]
        assert tick["low"] <= opening <= tick["high"]
    after = opening if tick["auction"] else order_limit(limit, tick[key])
    assert min(opening, worst) <= after <= max(opening, worst)
    changes.append(
        dict(
            day=day,
            code=request["code"],
            side="buy" if buying else "sell",
            evidence=status,
            limit=limit,
            opening=opening,
            full_range=worst,
            applied=after,
            changed=after != before,
        )
    )


def simulate(a, s, start, end, mode, bar):
    _, _, lo, hi = execution.period(a, start, end)
    logs = np.zeros((hi - lo, 8))
    idx = {str(code): j for j, code in enumerate(a.codes)}
    counts = Counter()
    changes = []
    last = None
    account = pf.empty()
    filled = 0
    for t in range(lo, hi):
        day = str(a.days[t])
        if last:
            decisions = [
                reconcile.decision(a, t, idx[order["code"]], order)
                for order in last["orders"]
            ]
            exits = [
                reconcile.exit_decision(a, t, idx[pos["code"]], pos)
                for pos in account["positions"]
                if pos["exit_reason"]
            ]
            approved = [d for d in decisions if d["approved"]]
            tickers = [p["code"] for p in account["positions"]] + [
                d["code"] for d in approved
            ]
            assert len(tickers) <= 1
            ticks = {}
            for code in tickers:
                j = idx[code]
                z = reconcile.tick(a, t, j)
                z.update(auction=bool(a.auction[t, j]))
                request = (approved or exits or [None])[0]
                price_context(
                    z, t, j, day, request, bool(approved), mode, bar, counts, changes
                )
                ticks[code] = z
            receipt = dict(
                date=day, signal_day=last["date"], decisions=decisions, exits=exits
            )
            account, events = pf.settle(day, last, receipt, ticks)
            filled += sum(e["kind"] == "模型买入" for e in events)
        orders = []
        j = int(s[0][0, t, 0])
        if j >= 0 and not account["positions"]:
            assert s[1][0, t] and a.eligible[t, j]
            leg = cfg.BRANCHES[s[3][t]]
            budget = pf.budget(account, 1, 0, cfg.BUDGET_BP)
            symbol = str(a.codes[j])
            orders = [
                dict(
                    code=symbol,
                    name=symbol,
                    branch=leg.name,
                    budget=budget,
                    cap_bp=leg.cap,
                    exit=cfg.exit_terms(leg),
                    offer=list(cfg.OFFER),
                )
            ]
        last = dict(
            date=day,
            next_day=str(a.days[t + 1]) if t + 1 < hi else "",
            account=account,
            orders=orders,
            has_buy=bool(orders),
            has_sell=any(p["exit_reason"] for p in account["positions"]),
        )
        logs[t - lo] = [
            account["nav"],
            account["cash"],
            len(account["positions"]),
            account["closed"],
            account["won"],
            t if orders else -1,
            filled,
            account["drawdown"],
        ]
    df = evidence.frame(a.days[lo:hi], logs)
    if mode in ("proxy", "none"):
        ref = baseline.run(verified_orders.prices(a, mode == "none"), s, start, end)[0]
        np.testing.assert_allclose(df.nav, ref.nav, atol=1e-10, rtol=1e-10)
        for column in ("hold", "closed", "won", "entries", "raised"):
            assert np.array_equal(df[column], ref[column])
    return df, changes, dict(counts)


def run(older):
    a, s, starts, end, root = order_sources.context(older)
    folder = root / "bounds"
    folder.mkdir(parents=True, exist_ok=True)
    data = read(root / "minutes.json")["hashes"]

    @lru_cache(None)
    def bar(t, j):
        return load_bar(a, t, j, data)

    rows = []
    for start in starts:
        for mode in ("proxy", "single", "minute", "none"):
            df, changes, counts = simulate(a, s, start, end, mode, bar)
            total = evidence.summary(df)
            rows.append(dict(start=start, mode=mode, **total, checks=counts))
            if changes:
                pd.DataFrame(changes).to_csv(
                    folder / (start + "_" + mode + "_details.csv"), index=False
                )
            df.to_csv(folder / (start + "_" + mode + "_daily.csv"), index=False)
            print(
                start,
                mode,
                total["n"],
                total["w"],
                round(total["gain"], 4),
                round(total["dd"], 4),
                counts,
                flush=True,
            )
    put(folder / "report.json", rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--older", action="store_true")
    run(parser.parse_args().older)

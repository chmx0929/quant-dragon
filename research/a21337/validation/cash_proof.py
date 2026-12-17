"""Rebuild cash, inventory and daily equity directly from individual fills and raw closing prices.

No portfolio/reconciliation/ledger functions are called during reconstruction.
Share quantities are normalized model units. Exchange quotes are integer fen.
"""

from __future__ import annotations

import argparse
from math import isclose

import numpy as np
import pandas as pd

from . import settled, verified_orders
from .data import put


def close_fen(a, t, j):
    value = float(a.features[t, j, 8])
    assert np.isfinite(value) and value > 0
    fen = round(value * 100)
    assert int(a.low[t, j]) <= fen <= int(a.high[t, j])
    return fen


def rebuild(a, s, folder):
    days = pd.read_csv(folder / "daily.csv", dtype={"day": str})
    orders = pd.read_csv(
        folder / "orders.csv",
        dtype={"code": str, "entry": str, "signal": str, "trigger": str, "exit": str},
    )
    used = set()
    by_day = {r.entry: r for r in orders.itertuples()}
    assert len(by_day) == len(orders)
    nav = peak = cash = 1.0
    closed = wins = 0
    # A sale consumes the same identifier and units recorded on the last purchase.
    position = None
    j = -1
    units = initial_factor = prior = 0.0
    item = {}
    proof = []
    path = []
    last = ""
    expected = set(days.day[days.raised]) - {str(days.iloc[-1].day)}
    assert expected == set(orders.signal)
    aliases = {str(c): i for i, c in enumerate(a.codes)}
    for d in days.itertuples():
        day = d.day
        t = int(a.days.searchsorted(day))
        assert a.days[t] == day
        buy = exit_fen = 0
        entry = day in by_day
        quantity = 0.0
        if position:
            row = position
            assert not entry and day > row.entry
            assert (
                j == aliases[row.code]
                and units > 0
                and prior > 0
                and initial_factor > 0
            )
            if row.exit == day:
                assert row.trigger and row.trigger < day
                ask = int(a.floor[t, j])
                assert a.high[t, j] > ask > 0 and ask == row.ask
                px = int(a.open[t, j]) if a.auction[t, j] else int(a.low[t, j])
                exit_fen = max(ask, px)
                assert isclose(row.exit_price, exit_fen, abs_tol=1e-6)
                cash += units * exit_fen / 100 * a.factor[t, j]
                gain = exit_fen * a.factor[t, j] / (row.buy * initial_factor) - 1
                assert isclose(gain, row.gain, abs_tol=1e-10)
                closed += 1
                wins += int(gain > 1e-11)
                item.update(
                    sell=day,
                    ask=ask,
                    sold=exit_fen,
                    raw_return=exit_fen / row.buy - 1,
                    adjusted_return=gain,
                    corporate_action=abs(a.factor[t, j] / initial_factor - 1) > 1e-9,
                    portfolio_gain=cash / prior - 1,
                    exit_evidence=bool(a.auction[t, j]),
                    extra_days=int(row.extra_days),
                    holding_days=int(row.holding_sessions),
                )
                proof.append(item)
                assert isclose(row.used / prior * gain, cash / prior - 1, abs_tol=1e-10)
                position = None
        if entry:
            assert not position
            row = by_day[day]
            j = aliases[row.code]
            assert (
                row.signal == last
                and s[0][0, t - 1, 0] == j
                and s[1][0, t - 1]
                and a.eligible[t - 1, j]
            )
            # Legacy ledger stores signal close in yuan and actual trade in fen.
            assert round(100 * row.price) == close_fen(a, t - 1, j)
            assert isclose(row.budget, nav / 2, abs_tol=1e-9)
            assert isclose(cash, nav, abs_tol=1e-10)
            used.add(row.signal)
            bid = int(a.ref[t, j]) - 1
            if row.buy:
                assert (
                    a.allowed[t, j]
                    and row.limit == bid
                    and a.low[t, j] < bid
                    and a.floor[t, j] <= bid
                )
                buy = min(
                    int(a.open[t, j]) if a.auction[t, j] else int(a.high[t, j]), bid
                )
                assert buy == int(row.buy) and a.low[t, j] <= buy <= a.high[t, j]
                prior = nav
                initial_factor = float(a.factor[t, j])
                units = prior / 2 * 100 / bid / initial_factor
                cash -= buy * initial_factor / 100 * units
                assert cash >= nav * 0.5 - 1e-10 and isclose(
                    nav - cash, row.used, abs_tol=1e-9
                )
                position = row
                high = buy * initial_factor
                age = 0
                triggered = ""
                item = dict(
                    code=row.code,
                    signal=row.signal,
                    branch=int(row.branch),
                    entry=day,
                    bid=bid,
                    buy=buy,
                    used_fraction=row.used / prior,
                    entry_evidence=bool(a.auction[t, j]),
                    entry_at_open=buy == int(a.open[t, j]),
                )
            else:
                assert (
                    not a.allowed[t, j]
                    or a.low[t, j] >= bid
                    or bid < int(a.floor[t, j])
                    or a.open[t, j] <= 0
                    or a.floor[t, j] <= 0
                )
        nav = cash
        if position:
            row = position
            if a.open[t, j] > 0:
                quote = close_fen(a, t, j) * a.factor[t, j]
            else:
                assert day > row.entry
            assert isclose(quote / 100, a.mark[t, j], abs_tol=1e-7)
            quantity = units
            nav += units * quote / 100
            high = max(high, quote)
            age += 1
            if buy:
                item.update(
                    first_day_stock=quote / (buy * initial_factor) - 1,
                    first_day_portfolio=nav / prior - 1,
                )
            hold = 6 if row.branch == 2903 else 4
            due = age >= hold or (
                row.branch == 1277 and quote <= high * (0.97 + 1.0e-11)
            )
            if not triggered and due:
                assert row.trigger == day
                triggered = day
            if pd.notna(row.trigger) and row.trigger <= day:
                assert triggered == row.trigger
        peak = max(peak, nav)
        assert isclose(nav, d.nav, rel_tol=1e-10, abs_tol=1e-10) and isclose(
            cash, d.cash, abs_tol=1e-10
        )
        assert bool(position) == bool(d.hold) and isclose(
            1 - nav / peak, d.dd, abs_tol=1e-10
        )
        path.append(
            dict(
                day=day,
                nav=nav,
                cash=cash,
                units=quantity,
                buy=buy,
                sold=exit_fen,
                closed=closed,
                wins=wins,
            )
        )
        last = day
    assert used == expected and closed == days.closed.sum() and wins == days.won.sum()
    checked = pd.DataFrame(proof)
    errors = np.abs(pd.DataFrame(path).nav - days.nav)
    checked.to_csv(folder / "cash_proof.csv", index=False)
    gains = np.log1p(checked.portfolio_gain)
    first = np.log1p(checked.first_day_portfolio)
    if not position:
        assert isclose(gains.sum(), np.log(nav), abs_tol=1e-9)
    info = dict(
        days=len(days),
        orders=len(orders),
        closed=closed,
        won=wins,
        nav=nav,
        held=bool(position),
        abs_error=errors.max(),
        corporate_actions=int(checked.corporate_action.sum()),
        delay=int(checked.extra_days.sum()),
        entry_log=float(first.sum()),
        total_log=float(gains.sum()),
        after_log=float((gains - first).sum()),
        highest_stock_day=checked.first_day_stock.max(),
        lowest_stock_day=checked.first_day_stock.min(),
        highest_portfolio_day=checked.first_day_portfolio.max(),
        minimum_cash=float(days.cash.min()),
    )
    put(folder / "cash_proof.json", info)
    print(
        folder.name, len(orders), closed, round(nav, 5), info["abs_error"], flush=True
    )


def run(older):
    a, s, starts, end, root, _, _ = settled.context(older)
    for name, direct in (("matched", False), ("direct_only", True)):
        q = verified_orders.prices(a, direct)
        for start in starts:
            rebuild(q, s, root / name / (start + "_" + end))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--older", action="store_true")
    run(p.parse_args().older)

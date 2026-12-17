"""Synthetic stress using the production settlement code. Dates are labels, all quotes are artificial."""

from __future__ import annotations

from math import isclose

import pandas as pd

from config import a21337 as cfg
from online.a21337 import portfolio as pf

from .data import OUT, put

SYMBOL = "DEMO"


def stress(sealed):
    """Give a pending sale no liquidity for the given number of full trading days."""
    if not 0 <= sealed <= 10:
        raise ValueError("Synthetic fixture spans 0 to 10 fully locked sessions")
    days = pd.bdate_range("2022-03-01", periods=sealed + 3).strftime("%Y%m%d").tolist()
    branch = cfg.BREAKOUT
    size = cfg.BUDGET_BP / 10000
    order = dict(
        code=SYMBOL,
        name="构造情景",
        budget=size,
        branch=branch.buy,
        exit=cfg.exit_terms(branch),
        offer=list(cfg.OFFER),
        cap_bp=branch.cap,
    )
    account = pf.empty()
    reference = 1000
    paid = 990
    bid = 999
    path = []
    for i, day in enumerate(days[1:]):
        sell = bool(i)
        floor = (reference * 90 + 50) // 100
        ceiling = (reference * 110 + 50) // 100
        instruction = dict(
            code=SYMBOL,
            reference_fen=reference,
            floor_fen=floor,
            ceiling_fen=ceiling,
            limit_fen=floor if sell else bid,
        )
        last = dict(
            account=account,
            date=days[i],
            next_day=day,
            orders=[] if sell else [order],
            has_buy=not sell,
            has_sell=sell,
        )
        morning = dict(
            signal_day=days[i],
            date=day,
            decisions=[] if sell else [dict(instruction, approved=True)],
            exits=[dict(instruction, submit=True, entry_day=days[1])] if sell else [],
        )
        # Entry closes below the actual price paid by more than three per cent.
        # Once unlocked, one tick above the floor is enough to pass the strict-cross check.
        close = 950 if not sell else floor + int(i > sealed)
        quote = dict(
            traded=True,
            halted=False,
            st=False,
            auction=True,
            pre_close=reference,
            up_limit=ceiling,
            down_limit=floor,
            open=floor if sell else paid,
            high=close if sell else 999,
            low=floor if sell else 950,
            close=close,
            factor=1.0,
        )
        account, events = pf.settle(day, last, morning, {SYMBOL: quote})
        event = events[0]
        path.append(
            dict(
                offset=i,
                reference=reference,
                floor=floor,
                high=quote["high"],
                close=close,
                status=event["kind"],
                nav=account["nav"],
            )
        )
        if i <= sealed:
            assert not account["closed"] and len(account["positions"]) == 1
            pos = account["positions"][0]
            assert pos["entry_day"] == pos["trigger"] == days[1]
            assert pos.get("failed_exits", 0) == i
            assert event["kind"] == ("延卖" if sell else "模型买入")
        else:
            assert (
                not account["positions"]
                and account["closed"] == 1
                and account["won"] == 0
            )
            assert event["kind"] == "模型卖出" and event["reopened"]
            assert isclose(event["price"], floor / 100, abs_tol=1e-12)
            assert isclose(
                1 + size * (floor - paid) / bid, account["nav"], abs_tol=1e-12
            )
        reference = close
    return dict(
        synthetic=True,
        sealed=sealed,
        bid=bid,
        buy=paid,
        exit_fen=floor,
        stock_return=floor / paid - 1,
        account_return=account["nav"] - 1,
        dd=account["max_drawdown"],
        rows=path,
    )


def run():
    results = [stress(k) for k in [0, 1, 2, 3, 5, 10]]
    put(OUT / "release_results/lockdown.json", results)
    print(
        [
            (r["sealed"], r["exit_fen"], round(100 * r["account_return"], 2))
            for r in results
        ]
    )
    return results


if __name__ == "__main__":
    run()

"""Check order outcomes against unmodified positive-volume minute bars and split NAV returns.

No daily-range fallback in this check. It never fills an order at an estimated
timestamp. Aggregate log contributions are additive, not single-trade returns.
"""

from __future__ import annotations
import argparse
import numpy as np
import pandas as pd

from . import baseline as b, minutes, opening, resilience as rs, sizing
from .data import OUT, read, put, digest, END

HOME = OUT / "fill_audit"


def raw(folder, manifest):
    q = pd.read_csv(folder / "first_cross.csv", dtype={"day": str, "signal": str})
    rows = []
    for order in q.itertuples():
        path = minutes.path(order.code, order.day)
        if order.code + "_" + order.day not in manifest:
            rows.append(
                dict(day=order.day, code=order.code, side=order.side, available=False)
            )
            continue
        assert digest(path) == manifest[order.code + "_" + order.day]
        with np.load(path) as z:
            assert z["code"].item() == order.code and z["day"].item() == order.day
            have = z["volume"] > 0
            prices = z["ohlc"][have]
            mins = z["minute"][have]
            assert have.any()
        buy = order.side == "buy"
        crossed = (
            prices[:, 2] < order.reference if buy else prices[:, 1] > order.reference
        )
        mask = (prices[:, 1] >= order.price) & (prices[:, 2] <= order.price)
        first = np.flatnonzero(crossed)
        rows.append(
            dict(
                day=order.day,
                code=order.code,
                side=order.side,
                available=True,
                signal=order.signal,
                positive_bars=len(mins),
                first_raw_min=int(mins[first[0]]) if len(first) else None,
                order_fen=order.reference,
                paid=order.price,
                reported=order.crossed,
                support=order.support,
                minute_through=bool(len(first)),
                minute_in_range=bool(mask.any()) if order.crossed else False,
                agrees=order.crossed == bool(len(first)),
                fallback=not bool(order.extremes_verified),
            )
        )
    actual = pd.DataFrame(rows)
    x = actual.loc[actual.available]
    missing = x.loc[~x.agrees.astype(bool)]
    no_trade = x.loc[x.reported.eq(True) & x.minute_in_range.eq(False)]
    info = dict(
        orders=len(q),
        checked=len(x),
        matched=int(x.agrees.sum()),
        not_matched=missing[["day", "code", "side"]].to_dict("records"),
        fallback=int(x.fallback.sum()),
        fallback_matched=int(x.loc[x.fallback.eq(True), "agrees"].sum()),
        no_bar_containing_price=no_trade[
            ["day", "code", "side", "paid", "support"]
        ].to_dict("records"),
        observed=int(x.minute_through.sum()),
        reported=int(x.reported.sum()),
        direct=int(x.support.eq("direct").sum()),
        proxy=int(x.support.eq("proxy").sum()),
    )
    return actual, info


def split(folder):
    q = pd.read_csv(
        folder / "orders.csv", dtype={"entry": str, "signal": str, "exit": str}
    )
    q = q.loc[q.exit.notna()].copy()
    f = sizing.method()
    assert f == "fixed_5000"
    portion = q.used / (2 * q.budget)
    q["investment"] = portion
    q["gain_nav"] = q.gain * portion
    q["intraday_log"] = np.log1p(q.entry_day_gain * portion)
    q["full_log"] = np.log1p(q.gain_nav)
    q["next_log"] = q.full_log - q.intraday_log
    df = pd.read_csv(folder / "daily.csv", dtype={"day": str})
    if not read(folder / "report.json")["total"]["end_held"]:
        assert np.isclose(
            q.full_log.sum(), np.log(df.nav.iloc[-1]), rtol=1.0e-10, atol=1.0e-10
        )

    def stats(x):
        if x.empty:
            return dict(count=0)
        total_log = x.full_log.sum()
        return dict(
            count=len(x),
            won=int((x.gain > 1.0e-11).sum()),
            mean=x.gain.mean(),
            median=x.gain.median(),
            daily_best=x.entry_day_gain.max(),
            daily_worst=x.entry_day_gain.min(),
            max_portfolio_day_one=(x.investment * x.entry_day_gain).max(),
            log=total_log,
            first_log=x.intraday_log.sum(),
            remaining_log=x.next_log.sum(),
            first_log_share=x.intraday_log.sum() / total_log if total_log > 0 else None,
            compounding=np.expm1(total_log),
            best_day=x.loc[x.entry_day_gain.idxmax(), "entry"],
            best_code=x.loc[x.entry_day_gain.idxmax(), "code"],
            first_positive=(x.entry_day_gain > 1.0e-11).mean(),
            next_positive=(x.next_log > 1.0e-11).mean(),
        )

    info = dict(
        total=stats(q),
        by_branch={str(k): stats(v) for k, v in q.groupby("branch")},
        by_entry_year={str(k): stats(v) for k, v in q.groupby(q.entry.str[:4])},
        discount=stats(q[q.opening < q.limit]),
        equal=stats(q[q.opening == q.limit]),
        above=stats(q[q.opening > q.limit]),
    )
    return q, info


def check(folder, manifest, key):
    HOME.mkdir(exist_ok=True, parents=True)
    audit, result = raw(folder, manifest)
    audit.to_csv(HOME / (key + "_minute.csv"), index=False)
    table, info = split(folder)
    table.to_csv(HOME / (key + "_nav.csv"), index=False)
    put(HOME / (key + ".json"), dict(data=result, contribution=info))
    print(
        key,
        result["checked"],
        result["matched"],
        len(result["no_bar_containing_price"]),
        info["total"]["count"],
        info["total"]["first_log_share"],
        flush=True,
    )


def run():
    manifest = read(opening.ROOT / "minutes.json")["hashes"]
    for start in (b.START, b.OFFICIAL, b.COMMON, b.RECENT):
        check(rs.folder(start, END), manifest, start)


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    run()

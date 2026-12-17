"""Clock audit of two order protocols for the existing frozen, single-name signal.

A market participant cannot observe a clearing price, then enter the same call auction.
The post-auction control posts at the confirmed clearing price and checks later prints.
It never assumes an intraday fill at a strictly better price.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from functools import lru_cache
import numpy as np
import pandas as pd

from . import baseline as b, evidence as ev, execution as ex, minutes, opening, offers
from .data import END, put, read, tape, digest

ROOT = b.ROOT / "clocks"


@dataclass(frozen=True)
class Timing:
    # The main scenario assumes a public auction signal before 09:30 and a minute for submission.
    submitted: int = 931
    confirmed: bool = True
    require_open: bool = True
    touch: bool = False
    through: int = 1500
    tick: int = 0
    avoid_large_drop: bool = False


class Data:
    def __init__(self, a, signal):
        self.a = a
        self.s = signal
        self.hashes = read(opening.ROOT / "minutes.json")["hashes"]

    @lru_cache(maxsize=3000)
    def get(self, t, j):
        a = self.a
        path = minutes.path(str(a.codes[j]), str(a.days[t]))
        if not path.exists() or not self.hashes.get(str(a.codes[j]) + "_" + str(a.days[t])):
            return None
        assert digest(path) == self.hashes[str(a.codes[j]) + "_" + str(a.days[t])]
        with np.load(path, allow_pickle=False) as z:
            assert z["day"].item() == a.days[t] and z["code"].item() == a.codes[j]
            active = z["volume"] > 0
            time = z["minute"][active].astype(int)
            price = z["ohlc"][active].astype(int)
        # An official final mark can exist with no closing call volume. Such a mark is not an execution.
        if not len(time) or price[:, 1].max() != a.high[t, j] or price[:, 2].min() != a.low[t, j]:
            return None
        return time, price

    def fill(self, t, j, terms):
        a = self.a
        opening = int(a.open[t, j])
        ref = int(a.ref[t, j])
        ordinary = bool(a.allowed[t, j] and 0 < a.floor[t, j] < ref < a.ceil[t, j] < 9999900)
        if not ordinary:
            return 0, 0, 0, "denied"
        if opening >= ref:
            return 0, 0, 0, "not_discounted"
        if terms.confirmed and not a.auction[t, j]:
            return 0, 0, 0, "not_confirmed"
        bid = opening + terms.tick
        bid = min(ref - 1, bid)
        if bid < a.floor[t, j] or bid <= 0:
            return 0, 0, 0, "no_tick"
        q = self.get(t, j)
        if q is None:
            return bid, 0, 0, "missing"
        tm, px = q
        if terms.require_open and not (tm[0] == 930 and px[0, 0] == opening):
            return 0, 0, 0, "uncertain_first_print"
        if terms.avoid_large_drop:
            # Stress failed acceptance when the initial market moves over 2% in the submission window.
            in_window = (tm > 930) & (tm <= terms.submitted)
            if np.any(px[in_window, 2] * 102 < bid * 100):
                return bid, 0, 0, "adverse_acceptance"
        crossed = (tm > terms.submitted) & (tm <= terms.through) & (px[:, 2] < (bid + int(terms.touch)))
        if not crossed.any():
            return bid, 0, 0, "resting"
        hit = int(np.flatnonzero(crossed)[0])
        price = min(bid, int(px[hit, 1]))
        return bid, price, int(tm[hit]), "cross"

    def run(self, terms, start, end=END, portion=0.5, mode=ex.RANGE, skip=None):
        a = self.a
        quote = ex.quotes(a)
        p, g, config = self.s[:3]
        nav = cash = top = 1.0
        book = None
        pending = None
        fills = wins = n = 0
        rows = []
        dates = []
        events = []
        for t in range(a.days.searchsorted(start), a.days.searchsorted(end, "right")):
            if pending is not None:
                assert book is None and pending[0] == t - 1
                s, j, budget = pending
                bid, price, first, reason = self.fill(t, j, terms)
                rec = dict(
                    signal=a.days[s],
                    entry=a.days[t],
                    code=a.codes[j],
                    bid=bid,
                    paid=price,
                    time=first,
                    reason=reason,
                    exited="",
                    gain=0.0,
                    outlay=0.0,
                    lot=portion,
                    open=int(a.open[t, j]),
                    ref=int(a.ref[t, j]),
                    confirmed=bool(a.auction[t, j]),
                )
                if price:
                    assert (
                        bid <= a.ref[t, j] - 1
                        and price <= bid
                        and a.allowed[t, j]
                        and first > terms.submitted
                    )
                    fills += 1
                    booked = budget * price / bid
                    cost = price * 0.01 * a.factor[t, j]
                    cash -= booked
                    assert cash >= -1.0e-9
                    rec["outlay"] = booked
                    book = dict(
                        t=t,
                        j=j,
                        size=booked / cost,
                        cost=cost,
                        high=cost,
                        due=0,
                        terms=config[0, s, 4:8],
                        record=rec,
                    )
                events.append(rec)
                pending = None
            value = 0.0
            if book is not None:
                j = book["j"]
                if book["due"] and t >= book["due"]:
                    assert book["t"] < t
                    sale = ex.sale_value(quote, t, j, mode)
                    if sale >= 0:
                        n += 1
                        gain = sale / book["cost"] - 1.0
                        wins += int(gain > 1.0e-11)
                        cash += sale * book["size"]
                        book["record"].update(
                            exited=a.days[t],
                            gain=gain,
                            exit_price=sale * 100 / a.factor[t, j],
                            deferred=t - book["due"],
                        )
                        book = None
            if book is not None:
                j = book["j"]
                mark = a.mark[t, j]
                value = book["size"] * mark
                book["high"] = max(book["high"], mark)
                age = t - book["t"] + 1
                if not book["due"] and ex.exit_reason(
                    age, mark, book["cost"], book["high"], *book["terms"]
                ):
                    book["due"] = t + 1 + int(mode == ex.RANGE_DELAY)
            nav = cash + value
            top = max(top, nav)
            if book is None and g[0, t] and p[0, t, 0] >= 0 and (skip is None or not skip[t]):
                j = int(p[0, t, 0])
                assert a.eligible[t, j]
                pending = (t, j, cash * portion)
            rows.append(
                [nav, cash, int(book is not None), n, wins, t if pending else -1, fills, 1 - nav / top]
            )
            dates.append(a.days[t])
        df = ev.frame(np.array(dates), np.array(rows))
        return df, pd.DataFrame(events)


def report():
    a = offers.proxy(tape(END), earlier=True)
    s = b.inputs(a)
    data = Data(a, s)
    terms = Timing()
    scenarios = dict(
        observed=terms,
        after_auction=Timing(submitted=930),
        after_5m=Timing(submitted=935),
        after_15m=Timing(submitted=945),
        after_30m=Timing(submitted=1000),
        before_noon=Timing(through=1130),
        proof_only=Timing(require_open=False),
        unverified_open=Timing(confirmed=False, require_open=False),
        touch=Timing(touch=True),
        harder=Timing(tick=-1),
        guard=Timing(avoid_large_drop=True),
    )
    for start, end in b.RANGES:
        path = ROOT / (start + "_" + end)
        path.mkdir(exist_ok=True, parents=True)
        stats = {}
        for key, params in scenarios.items():
            df, q = data.run(params, start, end)
            stats[key] = dict(
                summary=ev.summary(df), terms=asdict(params), counts=q.reason.value_counts().to_dict()
            )
            if key == "observed":
                q.to_csv(path / "orders.csv", index=False)
                df.to_csv(path / "daily.csv", index=False)
                put(path / "report.json", ev.summarize_path(df))
        for key, mode in [
            ("defer", ex.RANGE_DEFER),
            ("delay", ex.RANGE_DELAY),
            ("worse_exit", ex.ADVERSE),
        ]:
            df, q = data.run(terms, start, end, mode=mode)
            stats[key] = dict(summary=ev.summary(df))
        df, q = data.run(terms, start, end, portion=1.0)
        stats["full"] = dict(summary=ev.summary(df))
        for title, fltr in [
            ("resting", ex.RANGE),
            ("no_improvement", ex.ADVERSE),
            ("both_ticks", ex.RANGE_TICK),
        ]:
            plan = s[2].copy()
            plan[:, :, 9] = 5000
            df, orders = b.run(a, (s[0], s[1], plan), start, end, fltr)
            stats[title] = dict(summary=ev.summary(df))
            if title == "resting":
                df.to_csv(path / "resting.csv", index=False)
                put(path / "resting.json", ev.summarize_path(df))
        put(path / "clock.json", stats)
        print(
            start,
            end,
            {
                k: [
                    int(stats[k]["summary"]["n"]),
                    *[round(float(stats[k]["summary"][m]), 4) for m in ("rate", "gain", "dd")],
                ]
                for k in ["observed", "after_5m", "guard", "resting", "no_improvement"]
            },
            flush=True,
        )


if __name__ == "__main__":
    report()

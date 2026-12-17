"""Reconcile scheduled day orders to independent 1-minute OHLC. No minute price is used to select."""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from . import evidence as ev, ladder, minutes, offers
from .data import DEV, END, read, digest, put, tape


# Index zero is the opening print. The remaining samples are minute closes.
CLOCK = np.array([925, *minutes.WINDOWS])
N = len(CLOCK)


def bars(file):
    with np.load(file) as z:
        traded = z["volume"] > 0
        time = z["minute"][traded]
        values = z["ohlc"][traded].astype(float)
        assert len(values) and (time[1:] > time[:-1]).all()
        assert file.parent.name == z["code"].item() and file.stem == z["day"].item()
    op, hi, lo, cl = values.T
    slots = CLOCK.searchsorted(time)
    assert np.array_equal(CLOCK[slots], time)
    marks = np.full(N, np.nan)
    marks[0] = op[0]
    marks[slots] = cl
    index = np.maximum.accumulate(np.where(np.isfinite(marks), np.arange(N), 0))
    marks = marks[index]
    highs = marks.copy()
    lows = marks.copy()
    highs[slots] = hi
    lows[slots] = lo
    return marks, highs, lows, int(slots[0]), len(slots)


def daily(a, t, j):
    op, hi, lo = a.open[t, j], a.high[t, j], a.low[t, j]
    close = round(float(a.features[t, j, 8]) * 100)
    q = np.full(N, float(op))
    q[-1] = close
    return q, np.full(N, float(hi)), np.full(N, float(lo)), N - 1, 0


def get(a, t, j, manifest):
    code, day = str(a.codes[j]), str(a.days[t])
    file = minutes.path(code, day)
    if not file.exists() or not manifest.get(code + "_" + day):
        return daily(a, t, j), "missing"
    assert digest(file) == manifest[code + "_" + day]
    raw = bars(file)
    q, hi, lo, _, _ = raw
    checks = (
        q[0] == a.open[t, j],
        hi.max() == a.high[t, j],
        lo.min() == a.low[t, j],
        q[-1] == round(a.features[t, j, 8] * 100),
    )
    fail = [k for k, x in zip(("open", "high", "low", "close"), checks) if not x]
    if not fail:
        return raw, ""
    if fail == ["open"]:
        # Match high, low and close independently. A zero-volume 9:30 bar is not an execution.
        # Keep the disputed open out of the minute-close series, and report it separately.
        q[0] = hi[0] = lo[0] = a.open[t, j]
        return raw, "open"
    # Use a conservative daily interval for the NAV bound where feeds disagree.
    return daily(a, t, j), ",".join(fail)


def series(q, hi, lo, hit, entry, exit_price):
    """Per-share wealth in fen, changes relative to committed cash until the next close."""
    mark = q.copy()
    high = hi.copy()
    low = lo.copy()
    if entry is not None:
        assert hit is not None and exit_price is None
        # No pre-purchase highs or lows. Within the fill minute the order of prints is unknown.
        mark[:hit] = entry
        high[:hit] = entry
        low[:hit] = entry
        high[hit] = max(entry, hi[hit])
        low[hit] = min(entry, lo[hit])
        return mark - entry, high - entry, low - entry
    if exit_price is not None:
        assert hit is not None
        mark[hit:] = exit_price
        high[hit:] = exit_price
        low[hit + 1 :] = exit_price
        low[hit] = min(low[hit], exit_price)
        if hit == 0:
            low[0] = exit_price
    return mark, high, low


def valuation(a, df, orders, policy, folder, manifest):
    ticks = df.day.to_numpy()
    base = int(a.days.searchsorted(ticks[0]))
    assert np.array_equal(a.days[base : base + len(df)], ticks)
    start_cash = np.r_[1.0, df.cash.to_numpy()[:-1]]
    point = np.tile(start_cash[:, None], (1, N))
    high = point.copy()
    low = point.copy()
    issues = []
    audit = []
    symbol_days = matches = 0
    for row in orders:
        i, b, j, _, bid, opening, _, paid, trigger, _, exit_at = map(int, row[:11])
        if not a.allowed[b, j] or bid <= 0:
            assert paid == 0
            continue
        cost = paid * 0.01 * a.factor[b, j]
        quantity = row[12] * 100.0 / bid / a.factor[b, j]
        until = (exit_at + 1 if exit_at else len(a.days)) if paid else b + 1
        for t in range(b, until):
            code, day = str(a.codes[j]), str(a.days[t])
            u = t - base
            if a.open[t, j] <= 0:
                assert b < t and t != exit_at
                value = quantity * a.mark[t, j]
                point[u] += value
                high[u] += value
                low[u] += value
                continue
            symbol_days += 1
            (q, hi, lo, first, count), err = get(a, t, j, manifest)
            if err:
                issues.append(dict(day=day, code=code, reason=err))
            else:
                matches += 1
            entry = sell = hit = None
            # For a missing minute file all extrema may have occurred inside one minute.
            buying = t == b
            due = trigger and t > trigger
            if buying or due:
                ask = 0
                conservative = day >= a.auction_start and not a.auction[t, j]
                if buying:
                    threshold = bid
                    direction = "buy"
                    crossed = lo < bid
                    outcome = paid > 0
                    expected = (
                        min(a.high[t, j] if conservative else opening, bid)
                        if crossed.any()
                        else 0
                    )
                    actual = paid
                    can_match = True
                else:
                    ask = ladder.offer(
                        a.ref[t, j],
                        a.floor[t, j],
                        a.ceil[t, j],
                        cost,
                        a.mark[t - 1, j],
                        t - trigger - 1,
                        np.asarray(policy["ask"], np.int32),
                    )
                    threshold = ask
                    direction = "sell"
                    can_match = a.sale[t, j] or (
                        a.executable[t, j] and a.open[t, j] == a.floor[t, j]
                    )
                    crossed = hi > ask
                    outcome = exit_at == t
                    expected = (
                        max(a.low[t, j] if conservative else q[0], ask)
                        if crossed.any() and can_match
                        else 0
                    )
                    actual = (
                        round(cost * (1 + row[11]) * 100 / a.factor[t, j])
                        if outcome
                        else 0
                    )
                assert (
                    bool(crossed.any() and can_match) == outcome and expected == actual
                ), (
                    day,
                    code,
                    direction,
                )
                hit = int(np.argmax(crossed)) if outcome else None
                if err and err != "open":
                    hit = 1 if buying and outcome else N - 1 if outcome else None
                known = bool(a.auction[t, j])
                support = "direct" if day >= "20250116" else "proxy"
                if day < a.auction_start or not known:
                    support = "absent"
                at_open = bool(outcome and (q[0] < bid if buying else q[0] > ask))
                strict_open = at_open and support == "direct"
                event_time = None
                if hit is not None and err in ("", "open"):
                    event_time = 925 if strict_open else int(CLOCK[max(first, hit)])
                worst = actual
                if at_open and not strict_open:
                    worst = (
                        min(threshold, hi[first])
                        if buying
                        else max(threshold, lo[first])
                    )
                audit.append(
                    dict(
                        day=day,
                        code=code,
                        signal=a.days[i],
                        side=direction,
                        reference=threshold,
                        price=actual,
                        crossed=outcome,
                        open_through=at_open,
                        support=support,
                        first_cross=event_time,
                        bar_worst=worst,
                        source_ok=not err,
                        extremes_verified=err in ("", "open"),
                        price_bound=at_open and conservative,
                        bars=count,
                    )
                )
                if buying:
                    if not paid:
                        continue
                    entry = paid
                elif outcome:
                    sell = actual
            values = series(q, hi, lo, hit, entry, sell)
            size = quantity * a.factor[t, j] * 0.01
            for array, v in zip((point, high, low), values):
                array[u] += size * v
    closing = point[:, -1]
    error = abs(closing - df.nav.to_numpy())
    assert error.max() < 1.0e-7, (ticks[error.argmax()], error.max())
    assert np.all(low <= point + 1.0e-10) and np.all(high >= point - 1.0e-10)
    assert np.min(low) > 0

    def curve(x, y, clock):
        peaks = np.maximum.accumulate(np.r_[1.0, x.ravel()])[1:]
        dds = 1 - y.ravel() / peaks
        idx = int(np.argmax(dds))
        prior = int(np.argmax(np.r_[1.0, x.ravel()[: idx + 1]])) - 1

        def moment(i):
            return (
                dict(day=ticks[i // len(clock)], endpoint=int(clock[i % len(clock)]))
                if i >= 0
                else None
            )

        return dict(dd=float(dds[idx]), peak=moment(prior), trough=moment(idx))

    # Exclude unsupported opening prices as standalone time observations for the lower bound.
    observed = curve(point[:, 1:], point[:, 1:], CLOCK[1:])
    bound = curve(high, low, CLOCK)
    assert (
        df.dd.max() <= observed["dd"] + 1.0e-9
        and observed["dd"] <= bound["dd"] + 1.0e-9
    )
    order_data = pd.DataFrame(audit)
    order_data.to_csv(folder / "first_cross.csv", index=False)
    pd.DataFrame(
        dict(
            day=ticks,
            close=closing,
            observed_max=point.max(axis=1),
            observed_min=point.min(axis=1),
            high_bound=high.max(axis=1),
            low_bound=low.min(axis=1),
        )
    ).to_csv(folder / "intraday_path.csv", index=False)
    fills = order_data[order_data.crossed]
    direct = fills[fills.support == "direct"]
    report = dict(
        begin=ticks[0],
        end=ticks[-1],
        verified=matches,
        symbol_days=symbol_days,
        unverified=issues,
        verified_extremes=matches + sum(row["reason"] == "open" for row in issues),
        orders=len(audit),
        crossed=len(fills),
        buys=int((fills.side == "buy").sum()),
        sells=int((fills.side == "sell").sum()),
        open_crossed=int(fills.open_through.sum()),
        direct_at_open=int(direct.open_through.sum()),
        unconfirmed_at_open=int(
            (fills.open_through & (fills.support == "absent")).sum()
        ),
        ambiguous_first_minute=int((fills.price != fills.bar_worst).sum()),
        later_than_930=int((fills.first_cross > 930).sum()),
        after_1400=int((fills.first_cross > 1400).sum()),
        max_closing_error=float(error.max()),
        close_dd=float(df.dd.max()),
        observed=observed,
        conservative=bound,
    )
    put(folder / "minute_review.json", report)
    print(
        {k: v for k, v in report.items() if k != "unverified"},
        "gaps",
        len(issues),
        flush=True,
    )
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--dev", type=int)
    cli.add_argument("--start", default=ev.FIRST)
    opts = cli.parse_args()
    a = offers.proxy(tape(DEV if opts.dev is not None else END))
    policy, daily_frame, orders, folder = minutes.sample(a, opts.dev, opts.start)
    manifest = read(folder / "minutes.json")["hashes"]
    valuation(a, daily_frame, orders, policy, folder, manifest)

"""Download and freeze minute OHLC only for selected, previously scheduled symbols and days.

The minute cache is entirely separate from feature computation and model selection.
"""

from __future__ import annotations

from collections import defaultdict
import argparse
from io import BytesIO
from time import perf_counter, sleep

import numpy as np
import pandas as pd

from online.a21337 import provider as src
from . import evidence as ev, lock, offers, shortlist
from .data import OUT, ARTIFACTS, DEV, END, tape, read, put, digest

FOLDER = ARTIFACTS / "minute"
FIELDS = "ts_code,trade_time,open,high,low,close,vol,amount"
WINDOWS = [
    hour * 100 + minute
    for hour in range(9, 16)
    for minute in range(60)
    if 930 <= hour * 100 + minute <= 1130 or 1300 <= hour * 100 + minute <= 1500
]


def sample(a, identifier=None, start=ev.FIRST):
    if identifier is None:
        recipe, p, g, _, _ = lock.use(a)
        folder = ev.DEST / start
        assert start in (ev.TRIAL, ev.COMMON, ev.FIRST)
    else:
        assert a.days[-1] <= DEV
        recipe = read(shortlist.ROOT / "policies.json")[identifier]
        p, g, _, _ = lock.generate(a, recipe)
        folder = OUT / "development" / str(identifier) / start
    df, orders = ev.simulate(a, p, g, recipe, start)
    return recipe, df, orders, folder


def needed(a, orders):
    wanted = defaultdict(set)
    for r in orders:
        t, j, paid, exit_at = map(int, r[[1, 2, 7, 10]])
        if not a.allowed[t, j] or not r[4]:
            continue
        if paid:
            stop = exit_at + 1 if exit_at > 0 else len(a.days)
        else:
            stop = t + 1
        for d in range(t, stop):
            if a.open[d, j] > 0:
                wanted[str(a.codes[j])].add(d)
    return wanted


def batch(required, skip):
    groups = []
    for code, dates in sorted(required.items()):
        indices = []
        for t in sorted(dates):
            if skip(code, t):
                continue
            if indices and t - indices[0] > 24:
                groups.append((code, indices))
                indices = []
            indices.append(t)
        if indices:
            groups.append((code, indices))
    return groups


def request(api, code, days):
    def stamp(d):
        return str(pd.Timestamp(d).date())

    data = src.query(
        api,
        "stk_mins",
        FIELDS,
        ts_code=code,
        freq="1min",
        start_date=stamp(days[0]) + " 09:15:00",
        end_date=stamp(days[-1]) + " 15:10:00",
    )
    src.check(
        len(data) < 8000 and data.ts_code.eq(code).all() and data.trade_time.is_unique,
        "分钟行情日期重复、混入其他股票或截断",
    )
    stamps = pd.to_datetime(data.trade_time)
    check_time = stamps.dt.hour * 100 + stamps.dt.minute
    src.check(
        check_time.isin(WINDOWS).all() and stamps.dt.second.eq(0).all(),
        "分钟行情异常时间",
    )
    data = data.assign(day=stamps.dt.strftime("%Y%m%d"), t=check_time)
    return {day: f.sort_values("t") for day, f in data.groupby("day") if day in days}


def encode(frame, day, code):
    values = frame[["open", "high", "low", "close"]].to_numpy(np.float64)
    ticks = np.rint(values * 100)
    vol = frame.vol.to_numpy(float)
    src.check(
        np.isfinite(ticks).all()
        and np.isfinite(vol).all()
        and np.all(vol >= 0)
        and np.allclose(ticks, values * 100, rtol=0.0, atol=1.0e-4),
        "分钟价量异常",
    )
    v = ticks.astype(np.int32)
    positive = vol > 0
    src.check(
        positive.any() and np.all(v[positive] > 0) and not frame.t.duplicated().any(),
        "分钟有效成交为空",
    )
    op, hi, lo, cl = v[positive].T
    src.check(
        np.all(hi >= np.maximum(op, cl)) and np.all(lo <= np.minimum(op, cl)),
        "分钟高低价异常",
    )
    dest = BytesIO()
    np.savez_compressed(
        dest, day=day, code=code, minute=frame.t.to_numpy(np.int16), ohlc=v, volume=vol
    )
    return dest.getvalue()


def path(symbol, day):
    assert len(symbol) == 9 and symbol[:6].isdigit() and symbol[-3:] in (".SH", ".SZ")
    src.date(day)
    return FOLDER / symbol / (day + ".npz")


def gather(a, wanted, folder, delay=0.92):
    api = src.client()
    groups = batch(wanted, lambda code, t: path(code, a.days[t]).exists())
    total = sum(len(v) for v in wanted.values())
    print("minute", total, "symbol-days", len(groups), "requests", flush=True)
    tic = perf_counter()
    failed = []
    written = 0
    for i, (code, index) in enumerate(groups):
        then = perf_counter()
        days = list(map(str, a.days[index]))
        try:
            frames = request(api, code, days)
            for d in days:
                if d not in frames:
                    failed.append((code, d, "empty"))
                    continue
                src.atomic(path(code, d), encode(frames[d], d, code))
                written += 1
        except (ValueError, TypeError, KeyError) as err:
            failed.extend(
                (code, d, type(err).__name__)
                for d in days
                if not path(code, d).exists()
            )
            if len(failed) > 10 and not written:
                raise
            sleep(3)
        if i % 40 == 0:
            print(i, round(perf_counter() - tic, 2), written, len(failed), flush=True)
        sleep(max(0.01, delay - perf_counter() + then))
    output = {}
    for code, dates in wanted.items():
        for t in sorted(dates):
            day = str(a.days[t])
            file = path(code, day)
            if file.exists():
                output[code + "_" + day] = digest(file)
    assert len(output) + len(failed) == total
    report = dict(required=total, cached=len(output), failed=failed, hashes=output)
    folder.mkdir(exist_ok=True, parents=True)
    put(folder / "minutes.json", report)
    print(
        "missing",
        len(failed),
        "verified files",
        len(output),
        round(perf_counter() - tic, 1),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--dev", type=int)
    cli.add_argument("--start", default=ev.FIRST)
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--delay", type=float, default=1.0)
    args = cli.parse_args()
    a = offers.proxy(tape(DEV if args.dev is not None else END))
    recipe, df, orders, folder = sample(a, args.dev, args.start)
    wanted = needed(a, orders)
    if args.download:
        gather(a, wanted, folder, args.delay)
    else:
        print(
            "needs",
            sum(len(v) for v in wanted.values()),
            "from",
            len(wanted),
            "symbols",
            flush=True,
        )


if __name__ == "__main__":
    main()

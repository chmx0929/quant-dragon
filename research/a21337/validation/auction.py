"""Independent checks of indicative prices and opening prints. Never used in signal selection."""

from __future__ import annotations

import argparse
from io import BytesIO
from time import perf_counter, sleep
import numpy as np

from online.a21337 import provider as src
from .data import ARTIFACTS, DEV, END, STORE, OUT, tape, read, put, digest

DIRECTORY = ARTIFACTS / "preopen"
RECENT = "20250116"
START = "20180102"


def download(delay=0.99):
    pro = src.client()
    days = [d for d in np.load(STORE / "days.npy") if d >= START]
    days.extend(d for d in read(src.CACHE / "snapshot/20261216/calendar.json")["sessions"] if d > END)
    codes = np.load(STORE / "codes.npy")
    DIRECTORY.mkdir(parents=True, exist_ok=True)
    tic = perf_counter()
    missing = []
    for i, day in enumerate(days):
        path = DIRECTORY / (day + ".npz")
        if path.exists():
            continue
        try:
            start = perf_counter()
            r = src.query(
                pro, "stk_limit", "ts_code,trade_date,pre_close,up_limit,down_limit", trade_date=day
            )
            assert 3000 < len(r) < 6000 and r.trade_date.eq(day).all() and r.ts_code.is_unique
            arr = (
                r.set_index("ts_code")
                .reindex(codes)[["pre_close", "up_limit", "down_limit"]]
                .to_numpy(float)
            )
            refs = np.rint(np.nan_to_num(arr) * 100).astype(np.int32)
            sleep(max(0.01, delay - perf_counter() + start))
            proxy = np.zeros((len(codes), 3), np.int32)
            # The 2022-2025/01/15 proxy is already present in the frozen input matrix.
            if day < "20220101" or day >= RECENT:
                start = perf_counter()
                f = src.query(
                    pro,
                    "stk_auction_o",
                    "ts_code,trade_date,open,close,low,high,amount,vol",
                    trade_date=day,
                )
                assert 2000 < len(f) < 10000 and f.ts_code.is_unique and f.trade_date.eq(day).all()
                z = f.set_index("ts_code").reindex(codes)
                traded = (z.vol > 0) & (z.amount > 0)
                proxy[:, 0] = np.rint(z.open.where(traded, 0.0).fillna(0.0) * 100).astype(np.int32)
                proxy[:, 1] = (traded & (z.high == z.low) & (z.open == z.close)).to_numpy(np.int32)
                proxy[:, 2] = (traded & (abs(z.amount / z.vol - z.open) < 0.011)).to_numpy(np.int32)
                sleep(max(0.01, delay - perf_counter() + start))
            v = BytesIO()
            np.savez_compressed(v, day=day, refs=refs, proxy=proxy)
            src.atomic(path, v.getvalue())
        except (src.InputError, AssertionError) as exc:
            missing.append(day)
            print("missing", day, type(exc).__name__, flush=True)
            if len(missing) >= 4 and days[i - 3] == missing[-4]:
                raise
            sleep(5)
        if i % 80 == 0:
            print(i, len(days), day, round(perf_counter() - tic, 1), flush=True)
    if missing:
        raise ValueError(missing)
    put(
        DIRECTORY / "index.json",
        dict(
            codes=digest(STORE / "codes.npy"), hashes={d: digest(DIRECTORY / (d + ".npz")) for d in days}
        ),
    )
    print("done", len(days), round(perf_counter() - tic, 1), flush=True)


def checks(a):
    # Four masks. The auction proxy can include prints at 09:30, so cannot prove a 09:25 fill.
    known = np.zeros_like(a.valid, dtype=bool)
    exact = np.zeros_like(known)
    unitary = np.zeros_like(known)
    compatible = np.ones_like(known)
    info = read(DIRECTORY / "index.json")
    assert info["codes"] == digest(STORE / "codes.npy")
    for i, d in enumerate(a.days):
        if d < START:
            continue
        path = DIRECTORY / (d + ".npz")
        assert digest(path) == info["hashes"][d]
        with np.load(path) as z:
            assert z["day"].item() == d
            ref = z["refs"]
            p = z["proxy"]
        compatible[i] = (ref[:, 0] == a.ref[i]) & (ref[:, 1] == a.ceil[i]) & (ref[:, 2] == a.floor[i])
        if "20220101" <= d < RECENT:
            known[i] = a.auction[i]
            unitary[i] = known[i]
        else:
            known[i] = (p[:, 0] == a.open[i]) & (p[:, 0] > 0)
            unitary[i] = known[i] & (p[:, 1] > 0) & (p[:, 2] > 0)
        if d >= RECENT:
            exact[i] = a.auction[i]
    return known, unitary, exact, compatible


def report(a):
    proxy, single, exact, ok = checks(a)
    info = {}
    for year in range(2018, int(a.days[-1][:4]) + 1):
        w = (a.days >= str(year) + "0101") & (a.days <= str(year) + "1231")
        good = a.valid & w[:, None]
        match = good & (a.days >= RECENT)[:, None]
        info[year] = dict(
            priced=good.sum(),
            reference_difference=(good & ~ok).sum(),
            proxy=(proxy & good).sum(),
            proxy_single=(single & good).sum(),
            exact_sample=match.sum(),
            exact=(exact & match).sum(),
            proxy_but_no_match=(proxy & ~exact & match).sum(),
        )
    put(OUT / ("opening_" + a.days[-1] + ".json"), info)
    print(info)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--download", action="store_true")
    cli.add_argument("--full", action="store_true")
    cli.add_argument("--delay", type=float, default=0.99)
    args = cli.parse_args()
    if args.download:
        download(args.delay)
    report(tape(END if args.full else DEV))

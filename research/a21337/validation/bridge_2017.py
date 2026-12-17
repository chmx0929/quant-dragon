"""Fill a previously excluded early year for stress testing only. Preserve the frozen test files."""

from __future__ import annotations

import argparse
from time import monotonic, sleep
from io import BytesIO
import numpy as np

from online.a21337 import provider as src
from . import (
    baseline as b,
    distant_test as early,
    sizing,
    offers,
    evidence as ev,
    decision_path,
)
from .data import OUT, END, STORE, ARTIFACTS, read, digest, put, tape

ROOT = ARTIFACTS / "preopen_2017"
START = "20170101"
LAST = "20171231"


def fetch(delay):
    pro = src.client()
    codes = np.load(STORE / "codes.npy")
    days = np.load(STORE / "days.npy")
    last = 0.0

    def api(endpoint, fields, day):
        nonlocal last
        sleep(max(0.0, last + delay - monotonic()))
        last = monotonic()
        data = src.query(pro, endpoint, "ts_code,trade_date," + fields, trade_date=day)
        assert (
            2000 < len(data) < 8000
            and data.ts_code.is_unique
            and data.trade_date.eq(day).all()
        )
        return data.set_index("ts_code").reindex(codes)

    hashes = {}
    for i, d in enumerate(days[(days >= START) & (days <= LAST)]):
        path = ROOT / (d + ".npz")
        if not path.exists():
            frame = api("stk_limit", "pre_close,down_limit,up_limit", d)
            ref = np.rint(
                frame[["pre_close", "down_limit", "up_limit"]].fillna(0).to_numpy(float)
                * 100
            ).astype(np.int32)
            px = api("stk_auction_o", "open,vol,amount", d)
            op = np.rint(
                px.open.where((px.vol > 0) & (px.amount > 0), 0).fillna(0) * 100
            ).to_numpy(np.int32)
            blob = BytesIO()
            np.savez_compressed(blob, day=d, ref=ref, opening=op)
            src.atomic(path, blob.getvalue())
        hashes[d] = digest(path)
        if i % 50 == 0:
            print(d, len(hashes), flush=True)
    put(ROOT / "index.json", dict(hashes=hashes, codes=digest(STORE / "codes.npy")))


def add_openings(a):
    manifest = read(ROOT / "index.json")
    assert manifest["codes"] == digest(STORE / "codes.npy")
    good = a.references.copy()
    discrepancies = 0
    for t in range(a.days.searchsorted(START), a.days.searchsorted(LAST, "right")):
        d = a.days[t]
        path = ROOT / (d + ".npz")
        assert digest(path) == manifest["hashes"][d]
        with np.load(path) as z:
            assert z["day"].item() == d
            raw = np.column_stack((a.ref[t], a.floor[t], a.ceil[t]))
            official = z["ref"]
            if official.shape[1] == 4:
                # First archived batch also stored the numeric trade date before the quote fields.
                assert np.isin(official[:, 0], [0, int(d) * 100]).all()
                official = official[:, 1:]
            assert raw.shape == official.shape
            good[t] = (raw == official).all(axis=1) & (official > 0).all(axis=1)
            a.auction[t] = (z["opening"] == a.open[t]) & (a.open[t] > 0)
            discrepancies += int((a.valid[t] & ~good[t]).sum())
    a.auction_start = str(a.days[0])
    a.references = good
    for name in ("sale", "allowed", "buy", "executable"):
        setattr(a, name, getattr(a, name) & good)
    return discrepancies


def attached():
    a = offers.proxy(tape(END), earlier=True)
    n = add_openings(a)
    original = b.inputs(a)
    market = b.history(a)
    a.market = market
    s = early.inputs(a, START)
    i = int(a.days.searchsorted(b.START))
    for x, y in zip(original[:3], s[:3]):
        assert np.array_equal(x[:, i:], y[:, i:])
    return a, sizing.adjust(a, s, sizing.method()), n


def test():
    a, s, n = attached()
    result = {}
    for end in (LAST, END):
        df, orders = b.run(a, s, START, end)
        q = ev.ledger(a, orders, dict(ask=b.SALE))
        q["branch"] = s[3][orders[:, 0].astype(int)]
        key = START + "_" + end
        record = ev.summarize_path(df)
        record["trades"] = ev.trading(q, df)
        record["reference_failures_2017"] = n
        record["proof"] = decision_path.review(a, s, a.market, START, end)
        destination = b.ROOT / "bridge" / key
        destination.mkdir(exist_ok=True, parents=True)
        q.to_csv(destination / "orders.csv", index=False)
        df.to_csv(destination / "daily.csv", index=False)
        put(destination / "report.json", record)
        print(key, record["total"], flush=True)
        result[key] = dict(
            total=record["total"], proof=record["proof"], annual=record["annual"]
        )
    put(OUT / "extension_2017.json", result)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--delay", type=float, default=0.9)
    opt = p.parse_args()
    if opt.fetch:
        fetch(opt.delay)
    test()

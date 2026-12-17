"""Apply the production amount, volume and price test to the entire opening history.

No post-open fields affect features or orders. The earlier price-only proxy is
preserved for comparison. Even an amount-consistent proxy is not a call-auction
tape. For pre-2025-01-16 periods the direct-only sensitivity remains mandatory.
"""

from __future__ import annotations

import argparse
from io import BytesIO
from time import monotonic, sleep

import numpy as np
import pandas as pd

from online.a21337 import prints, provider as src
from . import distant_panel, distant_risk, issuer_check, verified_orders
from .data import STORE, read, put, digest

DIRECT = "20250116"
ROOT = verified_orders.ROOT / "print_source"


def endpoint(day):
    return ("stk_auction", "price") if day >= DIRECT else ("stk_auction_o", "open")


def legacy(day):
    key = "stk_auction_o"
    f = distant_risk.verified(distant_panel.path(key, day))
    assert not f.empty and f.trade_date.eq(day).all() and f.ts_code.is_unique
    return f.rename(columns={"open": "price"}).set_index("ts_code")[
        ["price", "vol", "amount"]
    ]


def raw(pro, day):
    api, field = endpoint(day)
    f = src.query(
        pro, api, "ts_code,trade_date," + field + ",vol,amount", trade_date=day
    )
    assert 2000 < len(f) < 8000 and f.ts_code.is_unique and f.trade_date.eq(day).all()
    return f.rename(columns={field: "price"}).set_index("ts_code")[
        ["price", "vol", "amount"]
    ]


def archived(path, day, sha):
    assert digest(path) == sha
    record = read(path)
    assert record["day"] == day and record["source"] == endpoint(day)[0]
    f = pd.DataFrame(record["opening"], columns=["code", "price", "vol", "amount"])
    assert f.code.is_unique and len(f) > 1400
    return f.set_index("code")


def collect(gap=1.02):
    pro = src.client()
    codes = np.load(STORE / "codes.npy")
    days = np.load(STORE / "days.npy")
    reused = read(issuer_check.ROOT / "observations.json")
    side = verified_orders.ROOT / "verification"
    additional = read(side / "index.json")["prices"]
    start = monotonic()
    next_tick = start
    saved = hits = 0
    meta = {}
    for i, day in enumerate(days):
        day = str(day)
        path = ROOT / "records" / (day + ".npz")
        if not path.exists():
            if day in reused:
                frame = archived(
                    issuer_check.ROOT / "observations" / (day + ".json"),
                    day,
                    reused[day],
                )
                hits += 1
            elif day in additional:
                frame = archived(
                    side / "observations" / (day + ".json"), day, additional[day]["sha"]
                )
                hits += 1
            else:
                sleep(max(0.0, next_tick - monotonic()))
                next_tick = monotonic() + gap
                frame = raw(pro, day)
                saved += 1
            buf = BytesIO()
            values = frame.reindex(codes).fillna(0).to_numpy(np.float64)
            np.savez_compressed(
                buf, day=day, px=values[:, 0], vol=values[:, 1], amount=values[:, 2]
            )
            src.atomic(path, buf.getvalue())
        meta[day] = digest(path)
        if i % 100 == 0:
            print(
                day,
                i,
                len(days),
                saved,
                hits,
                round(monotonic() - start, 1),
                flush=True,
            )
    put(
        ROOT / "manifest.json",
        dict(
            start=days[0], end=days[-1], codes=digest(STORE / "codes.npy"), files=meta
        ),
    )
    print("complete", len(meta), flush=True)


def derive(a, earlier):
    folder = ROOT / "earlier" if earlier else ROOT
    if not earlier:
        raw_meta = read(ROOT / "manifest.json")
        assert raw_meta["codes"] == digest(STORE / "codes.npy")
        assert np.array_equal(a.codes, np.load(STORE / "codes.npy"))
    masks = np.zeros_like(a.auction)
    rows = []
    for t, day in enumerate(a.days):
        if earlier:
            source = legacy(str(day)).reindex(a.codes)
        else:
            filename = ROOT / "records" / (day + ".npz")
            assert digest(filename) == raw_meta["files"][day]
            with np.load(filename) as z:
                assert z["day"].item() == day
                source = pd.DataFrame(
                    dict(price=z["px"], vol=z["vol"], amount=z["amount"]), index=a.codes
                )
        eligible = pd.DataFrame(dict(open=a.open[t] / 100.0), index=a.codes)
        accepted = prints.matched(eligible, source)
        masks[t] = eligible.index.isin(accepted)
        current = a.auction[t]
        changed = masks[t] ^ current
        rows.append(
            dict(
                day=day,
                source=endpoint(day)[0],
                raw=int((a.open[t] > 0).sum()),
                old=int(current.sum()),
                pass_check=int(masks[t].sum()),
                rejected=int((changed & current).sum()),
                added=int((changed & masks[t]).sum()),
            )
        )
    folder.mkdir(parents=True, exist_ok=True)
    np.save(folder / "passed.npy", masks)
    summary = pd.DataFrame(rows)
    summary.to_csv(folder / "coverage.csv", index=False)
    counts = summary.groupby("source").sum(numeric_only=True).to_dict(orient="index")
    put(
        folder / "coverage.json",
        dict(
            counts=counts,
            sha=digest(folder / "passed.npy"),
            csv=digest(folder / "coverage.csv"),
            source=digest(ROOT / "manifest.json") if not earlier else "distant",
        ),
    )
    print(counts, flush=True)
    return masks


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--older", action="store_true")
    parser.add_argument("--gap", type=float, default=1.02)
    args = parser.parse_args()
    if args.fetch:
        collect(args.gap)
    else:
        from .order_sources import context

        derive(context(args.older)[0], args.older)

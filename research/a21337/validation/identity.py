"""Check duplicate listings and distinguish exchange codes from historical provider aliases."""

from __future__ import annotations
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import numpy as np

from research.p01.business_grid.discovery import vintage
from . import distant_panel as dp, distant_risk as dr, distant_source as ds
from .data import OUT, read, put, digest

ROOT = OUT / "identity"
CHANGES = (
    ("000022.SZ", "001872.SZ", "20181226", "2018-12-26/1205690369"),
    ("000043.SZ", "001914.SZ", "20191216", "2019-12-16/1207164397"),
    ("601313.SH", "601360.SH", "20180228", "2018-02-23/1204428590"),
)
MAP = {a: b for a, b, _, _ in CHANGES}
PAIRS = set(MAP) | set(MAP.values())


def exchange_id(code, day):
    return next((a for a, b, d, _ in CHANGES if b == code and day < d), code)


def frame(kind, day):
    if day <= ds.END:
        return dr.verified(dp.path(kind, day))
    return dr.verified(vintage.SRC / kind / (day + ".parquet"))


def one(day):
    fields = ["open", "high", "low", "close", "pre_close", "amount"]
    data = frame("daily", day)
    duplicates = data[data.duplicated(fields, keep=False) & data.amount.gt(0)]
    repeated = []
    if not duplicates.empty:
        for _, z in duplicates.groupby(fields):
            repeated.append(tuple(sorted(z.ts_code.tolist())))
    status = dict(day=day)
    if day < "20200101":
        all_codes = {}
        for key in ["daily", "adj_factor", "stk_limit"]:
            z = data if key == "daily" else frame(key, day)
            all_codes[key] = z[z.ts_code.isin(PAIRS)].set_index("ts_code")
        for x, y, d, _ in CHANGES:
            stock = x[:6]
            for kind, quotes in all_codes.items():
                status[stock + "_" + kind] = int(x in quotes.index) + 2 * int(
                    y in quotes.index
                )
                if x in quotes.index and y in quotes.index:
                    f = {
                        "daily": fields,
                        "adj_factor": ["adj_factor"],
                        "stk_limit": ["up_limit", "down_limit"],
                    }[kind]
                    status[stock + "_" + kind + "_conflict"] = not np.allclose(
                        quotes.loc[x, f].to_numpy(float),
                        quotes.loc[y, f].to_numpy(float),
                        equal_nan=True,
                        rtol=0,
                        atol=1.0e-6,
                    )
    return status, repeated


def scan():
    ROOT.mkdir(parents=True, exist_ok=True)
    days = sorted(
        {d for d in read(ds.FOLDER / "calendar.json") if ds.FIRST <= d <= ds.END}
        | {p.stem for p in (vintage.SRC / "daily").glob("*.parquet") if p.stem > ds.END}
    )
    counts = Counter()
    summary = []
    with ThreadPoolExecutor(4) as pool:
        for k, (row, repeats) in enumerate(pool.map(one, days)):
            counts.update(repeats)
            summary.append(row)
            if k % 500 == 0:
                print(k, row["day"], len(counts), flush=True)
    table = pd.DataFrame(summary)
    table.to_csv(ROOT / "coverage.csv", index=False)
    overlap = dict(("%s|%s" % (x, y), counts.get((x, y), 0)) for x, y, _, _ in CHANGES)
    anomalies = {
        k: int(table[k].eq(True).sum()) for k in table if k.endswith("conflict")
    }
    observed = {"+".join(k): n for k, n in counts.items() if n >= 2}
    proof = [
        dict(
            before=x,
            after=y,
            effective=d,
            source="https://static.cninfo.com.cn/finalpage/" + u + ".PDF",
        )
        for x, y, d, u in CHANGES
    ]
    meta = dict(
        days=len(days),
        calendar=[days[0], days[-1]],
        recognized=overlap,
        collisions=observed,
        conflicts=anomalies,
        reference=proof,
        sha=digest(ROOT / "coverage.csv"),
    )
    put(ROOT / "duplicates.json", meta)
    print(meta, flush=True)


if __name__ == "__main__":
    scan()

"""Read-only provenance for long suspensions starting before a historical quote file.

The first later print is only an end marker for checking missing daily bars. It
must never enter the 96-day feature panel or become a morning trading flag.
"""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from online.a21337 import provider as src
from . import aligned, issuer_check
from .data import OUT, digest, put, read

ROOT = OUT / "old_anchors"


def targets():
    history = aligned.earlier()
    master = pd.read_csv(
        aligned.EARLY / "universe.csv",
        index_col="code",
        dtype=str,
        keep_default_na=False,
    )
    dates = history.days
    assert np.array_equal(master.index, history.codes)
    last = dates[int(dates.searchsorted("20110101")) - 41]
    records = []
    for code, row in master.iterrows():
        if row.list_date < dates[0] and row.first_seen > last:
            records.append((code, str(dates[0]), row.first_seen))
    # This was the only active-at-start symbol with no prior price before
    # the oldest required 2017 graph and a list date before the history file.
    records.append(("000033.SZ", "20151201", "20170103"))
    return sorted(records)


def source(loader, code, start, check_until):
    prior = loader.fetch(
        "daily",
        "ts_code,trade_date,close",
        ts_code=code,
        start_date="19901201",
        end_date=src.add(start, -1),
        limit=2,
    )
    assert 0 < len(prior) <= 2 and prior.ts_code.eq(code).all(), (code, "prior")
    last = prior.sort_values("trade_date").iloc[-1]
    assert last.trade_date < start and last.close > 0
    factors = loader.fetch(
        "adj_factor",
        "ts_code,trade_date,adj_factor",
        ts_code=code,
        trade_date=last.trade_date,
    )
    assert len(factors) == 1 and factors.ts_code.iloc[0] == code
    assert (
        factors.trade_date.iloc[0] == last.trade_date and factors.adj_factor.iloc[0] > 0
    )
    gap = loader.fetch(
        "daily",
        "ts_code,trade_date,close",
        ts_code=code,
        start_date=src.add(last.trade_date, 1),
        end_date=src.add(check_until, -1),
    )
    assert gap.empty, (code, len(gap))
    return dict(
        code=code,
        before=start,
        last_trade=last.trade_date,
        close=last.close,
        adj_factor=factors.adj_factor.iloc[0],
        no_print_before=check_until,
    )


def run(fetch):
    loader = issuer_check.Loader(1.12) if fetch else None
    cases = targets()
    print("anchors", len(cases), flush=True)
    files = {}
    for code, start, last in cases:
        path = ROOT / (code + ".json")
        if not path.exists() and loader:
            put(path, source(loader, code, start, last))
        item = read(path)
        assert (
            item["code"] == code
            and item["before"] == start
            and item["last_trade"] < start
        )
        assert (
            item["no_print_before"] == last
            and item["adj_factor"] > 0
            and item["close"] > 0
        )
        files[code] = digest(path)
        print(len(files), code, item["last_trade"], flush=True)
    index = ROOT / "sources.json"
    if fetch:
        put(index, files)
    assert files == read(index)


def load(day):
    result = {}
    for code, expected in read(ROOT / "sources.json").items():
        path = ROOT / (code + ".json")
        assert digest(path) == expected
        record = read(path)
        if record["before"] == day:
            assert record["last_trade"] < day
            result[code] = {
                k: record[k] for k in ("code", "last_trade", "close", "adj_factor")
            }
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    run(p.parse_args().fetch)

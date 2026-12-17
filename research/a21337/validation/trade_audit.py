"""Report only. A nullable object holding Python bool is unsafe with bitwise negation.

Published orders and daily bars are immutable inputs here. A price equal to the
opening price is distinct from an opening quote strictly crossing the limit.
"""

from __future__ import annotations

import argparse
import numpy as np
import pandas as pd

from .data import OUT, read, put, digest

ROOT = OUT / "release_results"


def flag(series):
    if not series.map(lambda v: isinstance(v, (bool, np.bool_))).all():
        raise ValueError("missing or non-boolean evidence in an applicable row")
    return series.to_numpy(dtype=bool)


def counters(orders):
    approved = flag(orders.eligible_morning)
    filled = orders.loc[orders.buy > 0]
    closed = filled.loc[filled.exit.notna() & filled.exit.ne("")]
    supported = flag(filled.opening_supported)
    exit_supported = flag(closed.exit_print)
    buy_crossed = (filled.opening < filled.limit).to_numpy()
    sale_crossed = (closed.exit_open > closed.ask).to_numpy()
    entry_equal = (filled.opening == filled.limit).to_numpy()
    sell_equal = (closed.exit_open == closed.ask).to_numpy()
    different = (
        np.abs(closed.exit_price.to_numpy() - closed.exit_open.to_numpy()) > 1e-6
    )
    assert np.array_equal(
        flag(filled.entry_at_open), (filled.buy == filled.opening).to_numpy()
    )
    assert np.array_equal(flag(closed.exit_at_open), np.logical_not(different))
    assert approved[orders.buy.to_numpy() > 0].all()
    assert np.isfinite(closed[["exit_open", "ask", "exit_price"]]).all().all()
    return dict(
        placed=len(orders),
        canceled=int(np.count_nonzero(~approved)),
        filled=len(filled),
        closed=len(closed),
        buy_above_limit_at_open=int((filled.opening > filled.limit).sum()),
        buy_equal_at_open=int(entry_equal.sum()),
        buy_crossed_at_open=int(buy_crossed.sum()),
        sell_equal_at_open=int(sell_equal.sum()),
        sell_crossed_at_open=int(sale_crossed.sum()),
        missing_opening_entry=int(np.count_nonzero(buy_crossed & ~supported)),
        missing_opening_exit=int(np.count_nonzero(sale_crossed & ~exit_supported)),
        sell_estimate_differs_from_open=int(different.sum()),
        entry_estimate_differs_from_open=int((filled.buy != filled.opening).sum()),
        special_exits=int(np.count_nonzero(flag(closed.exit_special))),
    )


def corrected(path):
    summary = read(path / "report.json")
    counts = counters(pd.read_csv(path / "orders.csv"))
    prior = summary["trades"]
    for key in set(prior).intersection(counts) - {"missing_opening_exit"}:
        assert prior[key] == counts[key], (key, prior[key], counts[key])
    # The legacy name implied a time that price equality alone cannot prove.
    prior.pop("full_day_after_open_sales", None)
    prior.update(counts)
    return summary


def audit(path):
    report = corrected(path)
    assert report == read(path / "report.json")
    expected = report["trades"]
    rows = pd.read_csv(path / "first_cross.csv")
    result = dict(mode=path.parent.name, start=path.name[:8], through=path.name[-8:])
    assert set(rows.side) == {"buy", "sell"}
    assert set(rows.support) <= {"absent", "proxy", "direct"}
    fills = rows.loc[flag(rows.crossed)]
    for side, name, count in [("buy", "entry", "filled"), ("sell", "exit", "closed")]:
        sample = fills.loc[fills.side.eq(side)]
        assert len(sample) == expected[count]
        eligible = sample.loc[flag(sample.open_through)]
        assert len(eligible) == expected[side + "_crossed_at_open"]
        parts = eligible.support.value_counts()
        assert parts.get("absent", 0) == expected["missing_opening_" + name]
        result[side + "_n"] = len(sample)
        result[side + "_equal"] = expected[side + "_equal_at_open"]
        result[side + "_through"] = len(eligible)
        for field in ("direct", "proxy", "absent"):
            result[side + "_" + field] = int(parts.get(field, 0))
    proof = read(path / "minute_review.json")
    assert result["buy_absent"] + result["sell_absent"] == proof["unconfirmed_at_open"]
    assert result["buy_direct"] + result["sell_direct"] == proof["direct_at_open"]
    assert result["buy_through"] + result["sell_through"] == proof["open_crossed"]
    assert len(fills) == proof["crossed"]
    return result


def collect(repair=False):
    results = []
    for root in [ROOT / "earlier", ROOT]:
        for file in sorted(root.glob("*/????????_????????/orders.csv")):
            folder = file.parent
            if repair:
                target = folder / "report.json"
                summary = corrected(folder)
                if summary != read(target):
                    put(target, summary)
            results.append(audit(folder))
    assert len(results) == 12
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--repair",
        action="store_true",
        help="Refresh only release diagnostic counts from unchanged trades",
    )
    results = collect(parser.parse_args().repair)
    for r in results:
        print(r["start"], r["mode"], r["buy_absent"], r["sell_absent"])
    path = ROOT / "opening_counts.csv"
    pd.DataFrame(results).to_csv(path, index=False, lineterminator="\n")
    print(len(results), digest(path))

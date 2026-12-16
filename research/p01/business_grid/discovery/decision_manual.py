"""以日序账户重新触发卖点、复核买卖时钟和所有空仓提案。交易数据与财报只做核验。"""

import argparse
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    announced_replay as ar,
    decision_review as dr,
    decision_set as ds,
    line_index as li,
    menu_cases as mc,
    month_shuffle as ms,
    nested,
    order_audit as quotes,
    pilots,
    risk_candidates as rc,
    roster_semantics,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = ds.DIR / "audit"
CHOICES = {"base": 2, "formal": 5, "independent": 16}


def plans(b, traces, source, sides):
    expert = sides.expert.to_numpy()
    q = b.book.iloc[expert].reset_index(drop=True)
    for k in ("market", "cap", "sell"):
        q[k] = sides[k].to_numpy()
    with np.load(nested.read(source, "recent_" + str(traces) + ".npz")) as f:
        p, s = f["p"], f["s"]
        ids = f["ids"]
        route = f["routes"]
        require(np.array_equal(b.dates, f["day"]), "日期不同")
    x = pd.read_parquet(
        nested.read(ds.ft.DIR / "recent", "features.parquet"),
        columns=["t", "j", "theme", "wave", "clear", "verified", "strong", "weak"],
    )
    used = np.unique(ids[ids >= 0])
    chosen = x.iloc[used]
    t = chosen.t.to_numpy(int)
    j = chosen.j.to_numpy(int)
    quality = sum(
        (chosen[k].to_numpy(np.int16) > 0).astype(np.int16) * (1 << i)
        for i, k in enumerate(("verified", "clear", "strong", "weak"))
    )
    require(((quality & 3) != 0).all(), "业务和同群缺失")
    b.tags.theme[t, j] = chosen.theme
    b.tags.wave[t, j] = chosen.wave
    b.tags.quality[t, j] = quality
    i, r = np.where(ids >= 0)
    require(
        np.array_equal(x.t.to_numpy()[ids[i, r]], r + b.a.begin)
        and np.array_equal(x.j.to_numpy()[ids[i, r]], p[i, r]),
        "选股截面变化",
    )
    return q, p, s, route


def masks(b, old, task):
    if task == "base":
        x, y = ms.eligibility(b.a)[1]
        return old[0] | x, old[1] | y
    path = ar.DIR / str(CHOICES[task]) / "recent"
    with np.load(nested.read(path, "masks.npz")) as f:
        return f["close"], f["pre"]


def sequence(task):
    tic = perf_counter()
    dest = DIR / task
    trace = CHOICES[task]
    root = dr.DIR / ("base" if task == "base" else "formal")
    sides = pd.read_csv(nested.read(root, "sides.csv"))
    methods = pd.read_csv(nested.read(root, "methods.csv"))
    reference = pd.read_parquet(nested.read(root, "orders.parquet"))
    reference = reference[(reference.begin >= 2022) & reference.scenario.eq(trace)]
    days = pd.read_parquet(nested.read(root, "daily.parquet"))
    days = days[(days.begin >= 2022) & days.scenario.eq(trace)]
    with rc.base(False) as (b, rows, old):
        del rows
        spec, p, s, route = plans(b, trace, root, sides)
        close, opened = masks(b, old, task)
        _, market = li.markets(b.a.market)
        order = []
        curves = []
        with (
            patch.object(b, "book", spec),
            patch.object(b.tags, "gates", market),
            mc.rebuilt(b, p, close, opened) as current,
        ):
            require(np.array_equal(current.sold, s), "退出时点重建失败")
            for ix, name in enumerate(methods.algo):
                for year in range(2022, 2027):
                    first = max(0, current.stamp(str(year) + "0101") - 1)
                    h, o = current.recheck(route[ix], start=first, miss=True)
                    order.append(o.assign(algo=name, begin=year))
                    curves.append(h.assign(algo=name, begin=year))
                if ix % 10 == 0:
                    print(task, ix, name, round(perf_counter() - tic, 1), flush=True)
            ledger = pd.concat(order, ignore_index=True)
            series = pd.concat(curves, ignore_index=True)
            idx = ["algo", "begin", "signal", "code", "entry", "exit"]
            reduced = ledger.merge(
                reference, on=idx, validate="one_to_one", suffixes=("", "_ref")
            )
            require(
                len(reduced) == len(ledger) == len(reference)
                and np.array_equal(reduced.k, reduced.k_ref)
                and np.array_equal(reduced.sale_id, reduced.sell_ref)
                and np.allclose(
                    reduced.net, reduced.net_ref, equal_nan=True, rtol=1e-10, atol=1e-10
                ),
                "逐单账户有异",
            )
            daily = series.merge(
                days,
                on=["algo", "begin", "day"],
                validate="one_to_one",
                suffixes=("", "_ref"),
            )
            require(
                len(series) == len(days) == len(daily)
                and np.allclose(daily.nav, daily.nav_ref, rtol=1.0e-10, atol=1.0e-10),
                "逐日现金变化不符",
            )
            check = quotes.quotations()
            unique = ledger.drop_duplicates(
                ["signal", "code", "cap", "entry", "exit_signal", "exit"]
            )
            sampled = pd.DataFrame(
                [quotes.check_ticket(current.a, check, w) for w in unique.itertuples()]
            )
            table(dest / "checks.csv", sampled)
            table(dest / "all.parquet", ledger)
            table(dest / "daily.parquet", series)
            print(
                task,
                len(daily),
                len(ledger),
                len(sampled),
                round(perf_counter() - tic, 2),
                flush=True,
            )
            watch = ledger[ledger.algo.isin(ds.WATCH)].reset_index(drop=True)
            table(dest / "orders.parquet", watch)
            proof = pilots.check_proofs(current.a, watch, dest)
            print(
                "evidence",
                task,
                len(proof),
                int(proof.verified.sum()),
                round(perf_counter() - tic, 2),
                flush=True,
            )
    files = [
        "all.parquet",
        "daily.parquet",
        "proof.parquet",
        "orders.parquet",
        "checks.csv",
        "ledger.csv",
    ]
    dump(
        dest / "audit.json",
        dict(
            items=len(ledger),
            daily=len(daily),
            checked=len(sampled),
            errors=float(sampled.error.max()),
            source=digest(__file__),
            input=digest(root / "audit.json"),
            files={f: digest(dest / f) for f in files},
        ),
    )


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=list(CHOICES))
    parser.add_argument("--review", action="store_true")
    args = parser.parse_args()
    if args.review:
        with patch.object(
            roster_semantics.roster_audit, "outpath", lambda _: DIR / args.task
        ):
            roster_semantics.review(args.task)
    else:
        sequence(args.task)


if __name__ == "__main__":
    main()

"""轮动弱段和强段共同复算，保持新的当晚选股只读取新的既往记录。"""

import json
from time import perf_counter
from unittest.mock import patch
import numpy as np
import pandas as pd
from . import (
    balance as ba,
    balance_focus as bf,
    nested,
    rank_changes as rc,
    rank_fiscal as fc,
    rank_proof as rp,
    rank_sources as src,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = ba.DIR / "interventions"


def catalogue():
    a = pd.read_csv(nested.read(src.DIR / "source", "list.csv"))
    b = pd.read_csv(nested.read(fc.DIR / "scenarios", "list.csv")).assign(
        category="fiscal"
    )
    columns = ["category", "trial", "label", "sha"]
    return pd.concat([a[columns], b[columns]], ignore_index=True)


def load(row):
    if row.category == "fiscal":
        path = fc.DIR / "scenarios" / str(row.trial)
        with np.load(nested.read(path, "series.npz")) as data:
            return list(zip(data["picks"], data["sold"], strict=True))
    title, positions = src.get(row.category, row.trial)
    require(title == row.label, "试验标记差异")
    return positions


def compare_ballots(path, row):
    if row.category == "fiscal":
        folder = fc.DIR / "evaluation" / str(row.trial)
        names = "ballot.csv"
    else:
        folder = rc.DIR / row.sha[:16]
        names = "months.csv"
    a = pd.read_csv(nested.read(path, "months.csv"))
    b = pd.read_csv(nested.read(folder, names))
    cols = ["positive", "share", "first_good", "second_good"]
    require(
        a[["update", "through", "second"]].equals(b[["update", "through", "second"]])
        and np.allclose(a[cols], b[cols], rtol=1e-11, atol=1e-11, equal_nan=True),
        "两次独立切换估计不一致",
    )


def run():
    from ..peers import load_panel

    started = perf_counter()
    listing = catalogue()
    table(DIR / "list.csv", listing)
    core = rc.assets()
    codes = np.array(load_panel()[0].codes)
    radio = rp.clock()
    control = pd.read_csv(nested.read(bf.DIR, "comparison.csv"))
    methods = {v.__name__: digest(v.__file__) for v in (rc, bf, ba)}
    unique = listing.drop_duplicates("sha")
    all0 = []
    for i, row in enumerate(unique.itertuples()):
        path = DIR / row.sha[:16]
        if (path / "audit.json").exists():
            signature = json.loads((path / "audit.json").read_bytes())
            require(
                signature["sha"] == row.sha and signature["methods"] == methods,
                "已计算的方法变化",
            )
            performance = pd.read_csv(nested.read(path, "performance.csv"))
        else:
            positions = load(row)
            require(src.checksum(positions) == row.sha, "拟单指纹有变")
            ballot, performance, ledger, signals = rc.evaluate(
                core, positions, radio, control, i == 0, codes
            )
            table(path / "months.csv", ballot)
            table(path / "performance.csv", performance)
            table(path / "ledger.parquet", ledger)
            np.savez_compressed(
                path / "signals.npz", plans=signals, days=core.present[0]
            )
            dump(
                path / "audit.json",
                dict(
                    sha=row.sha,
                    methods=methods,
                    files={
                        f: digest(path / f)
                        for f in (
                            "months.csv",
                            "performance.csv",
                            "ledger.parquet",
                            "signals.npz",
                        )
                    },
                ),
            )
        all0.append(performance.assign(sha=row.sha))
        print(
            i + 1,
            len(unique),
            row.category,
            row.trial,
            row.label,
            round(perf_counter() - started, 1),
            flush=True,
        )
    for row in listing.itertuples():
        compare_ballots(DIR / row.sha[:16], row)
    results = listing.merge(pd.concat(all0, ignore_index=True), on="sha")
    require(
        len(results) == len(listing) * len(bf.NAMES) * 5 * len(rc.LABELS), "归属漏组"
    )
    table(DIR / "comparison.csv", results)
    dump(
        DIR / "audit.json",
        dict(
            count=len(results),
            unique=len(unique),
            methods=methods,
            files={k: digest(DIR / k) for k in ("list.csv", "comparison.csv")},
        ),
    )


def main():
    init()
    with bf.switch(), patch.object(rc, "route", bf.route):
        run()


if __name__ == "__main__":
    main()

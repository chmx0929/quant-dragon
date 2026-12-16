"""仅重算与换股相交的替换实验，并按原索引合并完整结果。"""

from time import perf_counter
import argparse
import json
import numpy as np
import pandas as pd
from . import (
    catalog_change as cc,
    catalog_speed as fast,
    early_settlement as es,
    market_grid as mg,
    nested,
    relearn as rl,
    settlement_reach as sr,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = es.DIR / "adjusted"


def inputs():
    src, tape, control = cc.import_data(True)
    o, m = src.prices[-2:]
    with np.load(nested.read(es.DIR / "past", "update.npz")) as upd:
        require(
            np.array_equal(upd["days"], src.days)
            and np.array_equal(upd["codes"], src.codes),
            "换股表和价格不对应",
        )
        idx = upd["swap"]
        o[:, idx] = upd["opening"]
        m[:, idx] = upd["mark"]
        ids = upd["events"]
        require(
            np.array_equal(tape.sold[ids], upd["old"])
            or np.array_equal(tape.sold[ids], upd["sales"]),
            "退出表不对应",
        )
        if len(ids):
            tape.sold = tape.sold.copy()
            tape.sold[ids] = upd["sales"]
    return (src, tape, control), cc.import_data(False)


def correct():
    tic = perf_counter()
    a, b = inputs()
    _, items = cc.source()
    tests = pd.read_csv(nested.read(sr.DIR, "variants.csv"))
    cases = tests.key.unique()
    for i, key in enumerate(cases):
        output = DIR / key
        if (output / "audit.json").exists():
            meta = json.loads((output / "audit.json").read_bytes())
            require(
                meta["key"] == key
                and meta["source"] == digest(__file__)
                and meta["basis"] == digest(es.DIR / "past/audit.json"),
                "已修复结果需复核",
            )
            nested.read(output, "outcome.csv")
            continue
        x, y = cc.build(a, items[key]), cc.build(b, items[key])
        fixed = pd.concat(
            [mg.stable(x, a[2], True), mg.stable(y, b[2], False)], ignore_index=True
        )
        with fast.faster():
            adaptive, _ = rl.replay(x, y, output / "paths")
        report = pd.concat(
            [adaptive.assign(ranked=True), fixed.assign(ranked=False)],
            ignore_index=True,
        )
        table(output / "outcome.csv", report)
        dump(
            output / "audit.json",
            dict(
                key=key,
                basis=digest(es.DIR / "past/audit.json"),
                source=digest(__file__),
                files={
                    p: digest(output / p) for p in ("outcome.csv", "paths/audit.json")
                },
            ),
        )
        print(i + 1, len(cases), key, round(perf_counter() - tic, 1), flush=True)


def merge():
    results = pd.read_parquet(nested.read(cc.DIR, "scores.parquet"))
    cases = pd.read_csv(nested.read(sr.DIR, "variants.csv")).key.unique()
    keys = ["key", "ranked", "algo", "begin"]
    cols = ["n", "w", "equity", "dd", "combined"]
    rows = []
    for key in cases:
        out = pd.read_csv(nested.read(DIR / key, "outcome.csv")).assign(key=key)
        rows.append(out)
    change = pd.concat(rows, ignore_index=True)
    compare = results[results.key.isin(cases)].merge(
        change, on=keys, how="left", validate="many_to_one", suffixes=("_prev", "")
    )
    require(
        len(compare) == results.key.isin(cases).sum() and compare.equity.notna().all(),
        "修订记录不齐全",
    )
    compare["changed"] = np.any(
        np.abs(
            compare[cols].to_numpy() - compare[[k + "_prev" for k in cols]].to_numpy()
        )
        > 1e-10,
        axis=1,
    )
    for col in change.columns:
        if col in keys:
            continue
        results.loc[results.key.isin(cases), col] = compare[col].to_numpy()
    table(DIR / "scores.parquet", results)
    table(DIR / "correction.csv", compare)
    dump(
        DIR / "audit.json",
        dict(
            original=digest(cc.DIR / "audit.json"),
            replays=len(cases),
            observations=len(results),
            changed=int(compare.changed.sum()),
            source=digest(__file__),
            files={k: digest(DIR / k) for k in ("scores.parquet", "correction.csv")},
        ),
    )
    print(compare.groupby(["begin", "ranked"]).changed.sum())
    print("consolidated", len(results), int(compare.changed.sum()))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--merge", action="store_true")
    a = cli.parse_args()
    init()
    merge() if a.merge else correct()


if __name__ == "__main__":
    main()

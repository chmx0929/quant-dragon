"""剔除一类参数后从 2017 年起重新计算全部名次、开关和指令。"""

from time import perf_counter
import hashlib
import json
import argparse
import numpy as np
import pandas as pd
from . import nested, recipes, relearn as rl
from .common import digest, dump, init, table
from ..settings import require

DIR = rl.DIR / "deletions"


def variants(book):
    q = book.copy()
    indexed = recipes.coordinates().loc[q.entry].reset_index(drop=True)
    require(np.array_equal(indexed.setup, q.setup), "买点索引变化")
    extra = ["window", "level", "quality", "concept_gate", "ranking"]
    q[extra] = indexed[extra]
    yield "control", "原方案", np.arange(len(q))
    for variable in ["template", "setup", "mode", "market", "sell", "cap", *extra]:
        for label in pd.unique(q[variable]):
            yield variable, str(label), np.flatnonzero(q[variable] != label)
    for i in range(8):
        yield "only", str(i), np.flatnonzero(q.template == i)
    primary = q.template.isin([3, 6])
    yield "only", "3+6", np.flatnonzero(primary)
    yield "without", "3+6", np.flatnonzero(~primary)
    for mode in pd.unique(q["mode"]):
        yield "only_mode", mode, np.flatnonzero(q["mode"] == mode)


def apply(src, ix):
    require(
        len(np.unique(ix)) == len(ix) and np.all(ix[1:] > ix[:-1]) and len(ix) > 0,
        "模板次序不一致",
    )
    data = [(p[ix], s[ix]) for p, s in src.view[3]]
    return src.replacing(data, src.book.iloc[ix].reset_index(drop=True))


def collect(book):
    rows = []
    groups = {}
    for attribute, label, rows_used in variants(book):
        code = hashlib.sha256(rows_used.astype("<i4").tobytes()).hexdigest()
        groups[code] = rows_used
        rows.append(
            dict(dimension=attribute, label=label, count=len(rows_used), key=code)
        )
    return pd.DataFrame(rows), groups


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int)
    args = cli.parse_args()
    init()
    tic = perf_counter()
    a = rl.raw(True)
    b = rl.raw(False)
    q, index = collect(b.book)
    table(DIR / "items.csv", q)
    out = []
    for i, x in enumerate(q.drop_duplicates("key").itertuples()):
        if args.limit and i >= args.limit:
            break
        f = DIR / x.key[:16] if i else rl.DIR / "control"
        ix = index[x.key]
        if (f / "audit.json").exists():
            state = json.loads((f / "audit.json").read_bytes())
            require(
                state["source"] == digest(rl.__file__)
                and all(digest(f / key) == v for key, v in state["files"].items()),
                "重算底稿变化",
            )
            stats = pd.read_csv(nested.read(f, "scores.csv"))
        else:
            table(
                f / "index.csv", pd.DataFrame({"old": ix, "used": np.arange(len(ix))})
            )
            stats, _ = rl.replay(apply(a, ix), apply(b, ix), f, verbose=False)
        out.append(stats.assign(key=x.key))
        val = stats[(stats.begin == 2022) & (stats.algo == "b_r1104")].iloc[0]
        print(
            i + 1,
            len(index),
            x.dimension,
            x.label,
            int(val.n),
            int(val.w),
            round(val.equity, 4),
            round(val.dd, 4),
            round(perf_counter() - tic, 2),
            flush=True,
        )
    if not args.limit:
        results = q.merge(
            pd.concat(out, ignore_index=True), on="key", validate="many_to_many"
        )
        require(len(results) == len(q) * 9 * len(rl.PROFILES), "剔除试验缺失")
        table(DIR / "summary.csv", results)
        dump(
            DIR / "audit.json",
            dict(
                tests=len(q),
                unique=len(index),
                files={k: digest(DIR / k) for k in ("summary.csv", "items.csv")},
            ),
        )


if __name__ == "__main__":
    main()

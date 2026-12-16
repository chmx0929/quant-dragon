"""顺序读取无损分块，恢复参数频数、全空间得分分布和各退出方式极值。"""

import argparse
from functools import lru_cache
import json
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    catalog_source as cs,
    line_cross as lc,
    line_index as li,
    nested,
    shape_select_kernel as sk,
    shape_summary as ss,
    utility,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = li.DIR / "selection"
SELECT = ["line", "market", "cap", "sell"]
DTYPE = lc.sk.DTYPE
RISK = 2


@lru_cache(maxsize=2)
def tables(stage):
    base = li.DIR / "index" / str(RISK) / stage
    entries = pd.read_csv(nested.read(base, "entries.csv"))
    markets = pd.read_csv(nested.read(base, "markets.csv"))
    rules = (
        pd.read_csv(nested.read(cs.DIR / stage, "exits.csv"))
        .rename_axis("sell")
        .reset_index()
    )
    with np.load(nested.read(base, "index.npz")) as f:
        mapping = f["mapping"]
    require(
        mapping.shape == (len(entries), len(markets), 5) and len(rules) == 419,
        "均线参数表有误",
    )
    return entries, markets, rules, mapping


def source(tag):
    folder = lc.DIR / str(RISK) / tag
    info = json.loads((folder / "audit.json").read_bytes())
    stage = lc.SAMPLES[tag][0]
    root = li.DIR / "index" / str(RISK) / stage
    require(
        info["origin"] == digest(root / "audit.json")
        and info["sample"] == tag
        and info["risk"] == RISK,
        "参数和记录基准有异",
    )
    return folder


def annotate(x):
    entries, markets, rules, mapping = tables("recent")
    x = x.copy()
    x["open_bp"] = np.array(lc.GAPS)[x.cap]
    for key, base in [("line", entries), ("market", markets), ("sell", rules)]:
        before = len(x)
        x = x.merge(base, on=key, validate="many_to_one", sort=False)
        require(len(x) == before, "坐标索引缺失")
    return x


def results(record):
    df = pd.DataFrame({k: record[k] for k in DTYPE.names})
    df["win"] = df.w / df.n.replace(0, np.nan)
    return utility.annotate(df)


def recover(tag, points):
    ids = tables(lc.SAMPLES[tag][0])[-1][
        tuple(points[c].to_numpy() for c in SELECT[:3])
    ]
    exits = points.sell.to_numpy()
    raw = np.empty(len(points), DTYPE)
    order = np.argsort(ids)
    keys = ids[order]
    n = 0
    for a, b, arr in lc.stream(source(tag)):
        lo, hi = np.searchsorted(keys, [a, b])
        ix = order[lo:hi]
        raw[ix] = arr[ids[ix] - a, exits[ix]]
        n += len(ix)
    require(n == len(points), "没有取回全部结果")
    return results(raw)


def scan(tag):
    tic = perf_counter()
    dest = DIR / "distribution" / tag
    mapping = tables(lc.SAMPLES[tag][0])[-1]
    order = mapping.ravel()
    freq = np.bincount(order).astype(np.int64)
    ident = np.full(len(freq), len(order), dtype=np.int64)
    np.minimum.at(ident, order, np.arange(len(order)))
    require(
        (freq >= 1).all()
        and (np.diff(ident) > 0).all()
        and np.array_equal(order[ident], np.arange(len(freq))),
        "路径索引缺失",
    )
    base = ss.benchmark(tag)
    target = np.array([float(base[c]) if base else np.inf for c in utility.CHOICES])
    stats = np.zeros((419, len(ss.STATS)), np.int64)
    hist = np.zeros((419, 341), np.int64)
    best = np.full((419, 4), -1, np.int64)
    record = np.zeros((419, 4), DTYPE)
    maxima = np.full((419, 4), -1.0e8)
    total = 0
    sells = np.arange(419)[:, None]
    for a, b, arr in lc.stream(source(tag)):
        require(total == a, "分块顺序丢失")
        rows, values, num, h = sk.overview(arr, freq[a:b], 0, b - a, target)
        stats += num
        hist += h
        use = values > maxima
        best[use] = rows[use] + a
        maxima[use] = values[use]
        record[use] = arr[sells * 0 + rows, sells][use]
        total = b
        if a % (lc.CHUNK * 75) == 0 or b == len(freq):
            print(tag, b, len(freq), round(perf_counter() - tic, 1), flush=True)
    totals = stats.sum(0)
    require(
        total == len(freq)
        and totals[0] == len(order) * 419 == totals[1:4].sum()
        and hist.sum() == totals[3]
        and (best >= 0).all(),
        "全空间没有覆盖",
    )
    sell, which = np.indices(best.shape)
    line, market, cap = np.unravel_index(ident[best.ravel()], mapping.shape)
    coordinates = pd.DataFrame(
        dict(
            line=line,
            market=market,
            cap=cap,
            sell=sell.ravel(),
            objective=np.array(utility.CHOICES)[which.ravel()],
            maximum=maxima.ravel(),
        )
    )
    statsbest = results(record.ravel())
    measured = statsbest[list(utility.CHOICES)].to_numpy()[
        np.arange(len(statsbest)), which.ravel()
    ]
    require(
        np.allclose(measured, coordinates.maximum, rtol=1e-11, atol=1e-11),
        "得分校验不符",
    )
    winners = annotate(pd.concat([coordinates, statsbest], axis=1)).sort_values(
        ["objective", "maximum", *SELECT],
        ascending=[True, False, True, True, True, True],
    )
    peak = winners[winners.objective.eq("combined")].iloc[0]
    logs = dict(zip(ss.STATS, totals.tolist(), strict=True))
    table(dest / "max.csv", winners)
    table(
        dest / "counts.csv",
        pd.DataFrame(stats, columns=ss.STATS).rename_axis("sell").reset_index(),
    )
    table(
        dest / "hist.csv",
        pd.DataFrame(
            dict(bucket=np.arange(hist.shape[1]) / 10.0 - 20, count=hist.sum(0))
        ),
    )
    np.savez_compressed(dest / "hist.npz", sellers=hist)
    dump(
        dest / "audit.json",
        dict(
            stage=tag,
            benchmark=base,
            totals=logs,
            actual=total * 419,
            source=digest(__file__),
            kernel=digest(sk.__file__),
            inputs=digest(source(tag) / "audit.json"),
            files={
                k: digest(dest / k)
                for k in ("max.csv", "counts.csv", "hist.csv", "hist.npz")
            },
        ),
    )
    print(tag, logs, flush=True)
    print(
        tag, peak[[*SELECT, "n", "w", "equity", "dd", "combined"]].to_dict(), flush=True
    )


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tags", nargs="+", choices=tuple(lc.SAMPLES))
    args = parser.parse_args()
    for tag in args.tags:
        scan(tag)


if __name__ == "__main__":
    main()

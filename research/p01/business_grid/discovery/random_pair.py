"""同日同池随机错配，评估概念指数和同伴表现作为交易输入的增量。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import cohorts as c, counter, basket, blend_grid as bg, utility
from .common import init, dump, table, digest
from ..settings import require

SEED = 738241
CONDITIONS = ("打乱指数", "打乱同伴", "同时打乱")
START = (2022, 2025)


@njit(cache=True)
def permute(t, seed):
    rng = np.arange(len(t), dtype=np.int32)
    np.random.seed(seed)
    left = 0
    for i in range(len(t)):
        if i and t[i] != t[i - 1]:
            left = i
        if i > left:
            j = np.random.randint(left, i + 1)
            tmp = rng[i]
            rng[i] = rng[j]
            rng[j] = tmp
    return rng


@njit(cache=True, parallel=True)
def candidates(series, allowed, labels, ret, up, seed, count):
    t = series[0]
    n = series[5] - series[4]
    picked = np.full((count, 3, 4, n), -1, np.int16)
    groups = picked.copy()
    same = np.arange(len(t), dtype=np.int32)
    for i in prange(count):
        order = permute(t, seed + i)
        for mode in range(3):
            peers = same if mode == 0 else order
            theme = same if mode == 1 else order
            z, g = counter.best(
                series[0],
                series[1],
                series[2],
                series[3],
                series[4],
                series[5],
                allowed,
                labels,
                ret,
                up,
                peers,
                theme,
            )
            picked[i, mode] = z
            groups[i, mode] = g
    return picked, groups


@njit(cache=True, parallel=True)
def replay(order, members, settings, stocks, classes, sold, opening, mark, starts):
    width = len(settings)
    stop = stocks.shape[-1]
    result = np.zeros((len(stocks), len(starts), width, 4))
    for r in prange(len(stocks)):
        for j in range(width):
            key, slots, style, exclusive = settings[j]
            for s in range(len(starts)):
                begin = starts[s]
                path, n, w, _ = basket.simulate(
                    order[key],
                    members[key],
                    slots,
                    style,
                    exclusive,
                    stocks[r],
                    classes[r],
                    sold[r],
                    opening,
                    mark,
                    begin,
                    stop,
                )
                loss = 0.0
                peak = 1.0
                for k in range(len(path)):
                    peak = max(peak, path[k])
                    loss = max(loss, 1.0 - path[k] / peak)
                result[r, s, j, 0] = n[-1]
                result[r, s, j, 1] = w[-1]
                result[r, s, j, 2] = path[-1]
                result[r, s, j, 3] = loss
    return result


def inputs(a):
    rows = c.read(a)
    rows = rows[rows.k.ge(0)].reset_index(drop=True)
    q, series = counter.context(a, rows)
    base = next(counter.effects(q, len(a.names) - 1))
    lab = counter.Laboratory(a, q)
    original, theme = counter.choose(series, base)
    require(
        np.array_equal(lab.ref, original)
        and np.array_equal(lab.dates(original, theme), lab.sold),
        "正式计划或卖点改变",
    )
    dates = series[0]
    group = permute(dates, SEED)
    require(
        np.array_equal(np.sort(group), np.arange(len(dates)))
        and np.array_equal(dates, dates[group]),
        "随机日期错位",
    )
    for y in range(2023, 2027):
        end = int(
            np.searchsorted(
                dates, a.p.pos[min(d for d in a.p.days if d >= str(y) + "0101")]
            )
        )
        require(
            np.array_equal(permute(dates[:end], SEED), group[:end]),
            "截断改变历史随机顺序",
        )
    return lab, base, series


def play(lab, base, series, start, count, manual):
    chosen, concept = candidates(
        series, base.eligible, base.labels, base.companion, base.up, SEED + start, count
    )
    days = chosen.shape[-1]
    selected = chosen.reshape(-1, 4, days)
    labels = concept.reshape(-1, 4, days)
    sold = lab.dates(selected.reshape(-1, days), labels.reshape(-1, days)).reshape(
        -1, 4, days
    )
    threshold = np.array([max(0, lab.base.stamp(str(y) + "0101") - 1) for y in START])
    desc, order, members = lab.design
    config = desc[["key", "seats", "kind", "themes"]].to_numpy(np.int32)
    out = replay(
        order,
        members,
        config,
        selected,
        labels,
        sold,
        lab.base.opening,
        lab.base.mark,
        threshold,
    )
    if manual:
        for j in (0, 1, 2):
            portfolio = lab.make(selected[j], labels[j], sold[j])
            for pos, left in enumerate(threshold):
                for k in range(len(config)):
                    basket.verify(portfolio, lab.design, labels[j], k, left, days)
                    price, n, w, _ = basket.unit(
                        portfolio, lab.design, labels[j], k, left
                    )
                    p = np.r_[1.0, price]
                    expected = [
                        n[-1],
                        w[-1],
                        p[-1],
                        (1.0 - p / np.maximum.accumulate(p)).max(),
                    ]
                    require(
                        np.allclose(
                            out[j, pos, k], expected, rtol=1.0e-10, atol=1.0e-10
                        ),
                        "置换账户核对不符",
                    )
    x = pd.DataFrame(out.reshape(-1, 4), columns=["n", "w", "equity", "dd"])
    x[["n", "w"]] = x[["n", "w"]].astype(int)
    x["win"] = x.w / x.n.replace(0, np.nan)
    index = pd.MultiIndex.from_product(
        [range(start, start + count), CONDITIONS, START, counter.STRATEGIES],
        names=["draw", "method", "begin", "algo"],
    ).to_frame(index=False)
    return utility.annotate(index.join(x))


def summarize(values):
    original = pd.read_csv(c.root() / "results.csv", float_precision="round_trip")
    original = original[original.id.eq(0)].set_index(["begin", "algo"])
    comparison = []
    for (mode, begin, algo), x in values.groupby(["method", "begin", "algo"]):
        row = original.loc[(begin, algo)]
        item = dict(method=mode, begin=begin, algo=algo, rounds=len(x))
        for col in ("equity", "win", "dd", "combined"):
            target = row[col]
            p = x[col].dropna()
            if col == "combined":
                p = p[p.gt(-1.0e7)]
            item[col] = target
            for q in (5, 25, 50, 75, 95):
                item[col + str(q)] = p.quantile(q / 100)
            item[col + "_ahead"] = float(
                (target < p if col == "dd" else target > p).mean()
            )
        comparison.append(item)
    return pd.DataFrame(comparison)


def main():
    opt = argparse.ArgumentParser()
    opt.add_argument("--rounds", type=int, default=2000)
    opt.add_argument("--batch", type=int, default=200)
    args = opt.parse_args()
    init()
    start = perf_counter()
    with bg.active("lagged"):
        a = c.augment(bg.sources("lagged"))
        lab, base, series = inputs(a)
        raw = []
        tested = 0
        for i in range(0, args.rounds, args.batch):
            n = min(args.rounds - i, args.batch)
            raw.append(play(lab, base, series, i, n, True))
            tested += 3 * len(START) * len(counter.STRATEGIES)
            print(
                i + n,
                args.rounds,
                "verified",
                tested,
                round(perf_counter() - start, 1),
                flush=True,
            )
        values = pd.concat(raw, ignore_index=True)
        folder = c.root() / ("shuffle" if args.rounds >= 1000 else "sample_shuffle")
        table(folder / "results.parquet", values)
        summary = summarize(values)
        table(folder / "comparison.csv", summary)
        dump(
            folder / "check.json",
            dict(
                seed=SEED,
                draws=args.rounds,
                settings=len(values),
                manual=tested,
                checksum=digest(folder / "results.parquet"),
                inputs=digest(c.root() / "options.parquet"),
            ),
        )
        print(
            summary[summary.algo.isin(["年度三买点", "双仓"])][
                [
                    "method",
                    "begin",
                    "algo",
                    "equity",
                    "equity50",
                    "dd50",
                    "win50",
                    "combined_ahead",
                ]
            ]
            .round(4)
            .to_string(index=False),
            flush=True,
        )


if __name__ == "__main__":
    main()

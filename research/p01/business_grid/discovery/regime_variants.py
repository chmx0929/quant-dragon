"""对切换系统重算公司业务、同伴证据、行业替换以及否认信息的对照。"""

from contextlib import contextmanager
from unittest.mock import patch
import argparse
import numpy as np
import pandas as pd
from . import (
    allocations,
    bank,
    continuity as ct,
    continuity_variants as cv,
    month_links as ml,
    regime as rg,
    regime_review as rr,
    roster,
    smooth,
)
from ..settings import require
from .common import init, table

DIR = rg.DIR / "variants"
KEYS = (44232, 44233, 44665, 5208)
NAMES = tuple("r" + str(k) for k in KEYS)


def raw(bundle, prefix, points):
    result = []
    for t in points:
        stop = prefix + (int(t) + 1 if t else 0)
        start = stop - 480
        ranks = smooth.view(bundle, stop, 480)
        size = np.stack(
            [data[1][:, stop - 1] - data[1][:, start - 1] for data in bundle]
        )
        result.append(np.stack([ranks, size], axis=2))
    return np.array(result)


def branches(source, past, now, stored, config):
    days, names, states, positions, opening, mark = source
    n = len(days)
    prefix = len(past[0])
    points = ct.slices(days, "每月", prefix)
    full = smooth.stitching(stored, now)
    regular = raw(full, prefix, points)
    active = roster.observer(full[1][1], full[1][2], 7, 4, 1)[:, prefix:]
    output = []
    logs = []
    cache = {}
    for row, label in zip(config.itertuples(), NAMES, strict=True):
        require(
            row.choice == "仅反侧"
            and row.gate == 4
            and row.margin == 0.25
            and row.window == 480,
            "对照范围发生变化",
        )
        k = names.index(row.state)
        if k not in cache:
            restricted = smooth.stitching(
                rg.shadow(past, (k, False)), rg.shadow(source, (k, False))
            )
            cache[k] = raw(restricted, prefix, points)
        base = rg.comparison(regular, row.basis)[0]
        weak, count = rg.comparison(cache[k], row.basis)
        learning = rg.adjust(base, weak, count, row.penalty)
        output.append((base, learning, points, n, k))
        logs.append(label)
    return active, output, logs


def reselect(source, past, now, stored, config, book):
    active, data, labels = branches(source, past, now, stored, config)
    orders = []
    reports = []
    templates = book.template.to_numpy()
    shapes = pd.factorize(book.setup)[0]
    days, names, mask = source[:3]
    for (regular, conditional, points, end, k), name in zip(data, labels, strict=True):
        path = []
        for ix, grades in enumerate((regular, conditional)):
            ranks = rg.top(rg.regular(grades, templates), shapes, 0.25, points, end)
            path.append(ranks)
            for t in points:
                reports.append(
                    dict(
                        algo=name,
                        signal=days[t],
                        state=names[k],
                        positive=ix == 0,
                        first=ranks[0, t],
                        second=ranks[1, t],
                    )
                )
        orders.append(np.where(mask[:, k], path[0], path[1]))
    return np.array(orders), active, pd.DataFrame(reports)


@contextmanager
def run(method):
    previous = rg.historical(True)
    current = rg.historical(False)
    grid, normal, flags, _, scores = rr.params()
    config = grid.loc[list(KEYS)]
    ref = scores.set_index(["id", "begin"])
    batch = []
    series = allocations.series

    def record(b):
        batch.append((b.picks, b.sold))
        return series(b)

    def capture(b, now, past, out, item, label, anchor):
        require(len(batch) == 3, "三个风险口径记录数不符")
        positions = (
            [batch[0], batch[2], batch[1]] if method == "layers" else list(batch)
        )
        batch.clear()
        require(
            np.array_equal(positions[1][0], b.picks)
            and np.array_equal(positions[1][1], b.sold),
            "实际成交股票池错位",
        )
        source = (*current[:3], positions, b.opening, b.mark)
        selected, active, ranks = reselect(source, previous, now, past, config, b.book)
        summary, history, orders = cv.simulation(
            b, selected, active, config, item, label
        )
        if item == 0:
            require(
                np.array_equal(active, flags[4])
                and np.array_equal(selected, normal[config.group]),
                "原始切换不等价",
            )
            for v in summary.itertuples():
                anchor = ref.loc[(KEYS[NAMES.index(v.algo)], v.begin)]
                require(
                    np.allclose(
                        [getattr(v, k) for k in bank.DAILY],
                        anchor[bank.DAILY].to_numpy(float),
                        atol=1.0e-10,
                        rtol=1.0e-10,
                    ),
                    "原始收益错误",
                )
        for file, value in (
            ("members.csv", ranks),
            ("orders.parquet", orders),
            ("daily.parquet", history),
            ("summary.csv", summary),
        ):
            table(out / file, value)
        return summary

    with (
        patch.object(cv, "KEYS", KEYS),
        patch.object(cv, "NAMES", NAMES),
        patch.object(cv, "capture", capture),
        patch.object(ml, "capture", capture),
        patch.object(ml, "DIR", DIR),
        patch.object(cv, "DIR", DIR),
        patch.object(allocations, "series", record),
    ):
        yield


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("method", choices=("all", "denial", "layers"))
    opt = p.parse_args()
    with run(opt.method):
        if opt.method == "layers":
            cv.layers(0)
        else:
            ml.run(opt.method, 0)


if __name__ == "__main__":
    main()

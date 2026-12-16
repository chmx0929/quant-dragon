"""固定实际下单规则，估计不同成交额附近的历史表现。"""

from itertools import product
import json
import numpy as np
import pandas as pd
from . import (
    activity as ac,
    bank,
    basket,
    continuity as ct,
    period_bank as pb,
    regime as rg,
    utility,
)
from ..settings import require
from .common import init, table, dump, digest

DIR = ac.DIR / "stability"
GROUPS = {
    "五档": (80, 90, 100, 110, 120),
    "原线": (100,),
    "局部": (98, 99, 100, 101, 102),
    "十点内": (90, 95, 98, 99, 100, 101, 102, 105, 110),
    "大范围": (50, 75, 100, 125, 150),
    "全部": ac.SCALES,
}
WINDOWS = (480, 240, 510, 720)
MIXES = ("平均", "中位数", "最低", "最弱风险", "稳健均值")
BONUS = (0.25, 0.0, 0.1, 0.5)
GATES = (4, 0, 1)
WEIGHT = (0.5, 0.4, 0.6, 1.0)


def load():
    cases = []
    scores = []
    points = None
    for k in ac.SCALES:
        path = ac.path_for(k) / "recent"
        meta = json.loads((path / "audit.json").read_bytes())
        require(
            meta["scale"] == k
            and all(digest(path / key) == v for key, v in meta["files"].items()),
            "成交额手动复核变更",
        )
        z = pd.read_csv(path / "summary.csv")
        cases.append(z.assign(multiplier=k / 100))
        with np.load(path / "ranks.npz") as f:
            scores.append(f["scores"])
            if points is not None:
                require(np.array_equal(points, f["points"]), "重排日期变化")
            points = f["points"]
    table(ac.DIR / "comparison.csv", pd.concat(cases, ignore_index=True))
    return np.stack(scores), points


def aggregate(grades, which):
    scores = np.moveaxis(grades, 2, 1).reshape(-1, grades.shape[1], grades.shape[-1])
    eligible = (scores > -1.0e7).all(axis=0)
    if which == "最弱风险":
        result = grades.min(axis=2).mean(axis=0)
    elif which == "中位数":
        result = np.median(scores, axis=0)
    elif which == "最低":
        result = scores.min(axis=0)
    else:
        result = scores.mean(axis=0)
        if which == "稳健均值":
            result -= 0.5 * scores.std(axis=0)
    result[~eligible] = -1.0e8
    return result


def layout():
    plan = pd.DataFrame(
        product(GROUPS, WINDOWS, MIXES, BONUS),
        columns=["band", "window", "mix", "bonus"],
    )
    plan = plan.rename_axis("group").reset_index()
    pairs = plan.merge(pd.DataFrame(dict(gate=GATES)), how="cross")
    grid = (
        pairs.merge(pd.DataFrame(dict(first=WEIGHT)), how="cross")
        .rename_axis("id")
        .reset_index()
    )
    main = grid[
        (grid.window == 480)
        & (grid.mix == "平均")
        & (grid.bonus == 0.25)
        & (grid.gate == 4)
        & (grid["first"] == 0.5)
    ]
    return plan, pairs, grid, main


def schedule(raw, pts, book, stop):
    order = []
    shape = pd.factorize(book.setup)[0]
    templates = book.template.to_numpy()
    for name, window in product(GROUPS, WINDOWS):
        source = raw[
            [ac.SCALES.index(k) for k in GROUPS[name]], :, ac.WINDOWS.index(window)
        ]
        for key in MIXES:
            values = aggregate(source, key)
            grades = rg.regular(values, templates)
            for x in BONUS:
                order.append(rg.top(grades, shape, x, pts, stop))
    return np.stack(order)


def main():
    init()
    raw, pts = load()
    _, pairs, grid, primary = layout()
    table(DIR / "layout.csv", grid)
    with pb.assets(False) as b:
        order = schedule(raw, pts, b.book, len(b.dates))
        require(np.array_equal(ct.slices(b.dates, "每月", 1), pts), "重排时点不同")
        cuts = []
        for date in np.r_[ct.slices(b.dates, "每年", 1), b.size[1] - 1 - 35]:
            sub = pts[pts <= date]
            require(
                np.array_equal(
                    order[:, :, : date + 1],
                    schedule(raw[:, : len(sub)], sub, b.book, date + 1),
                ),
                "时间窗口泄露",
            )
            cuts.append(str(b.dates[date]))
        with np.load(ct.DIR / "recent/schedule.npz") as src:
            flags = src["enabled"]
            require(
                np.array_equal(order[primary.iloc[1].group], src["order"][10]),
                "原线未复现",
            )
        np.savez_compressed(
            DIR / "schedule.npz", order=order, enabled=flags, days=b.dates
        )
        keys = pairs[["group", "gate"]].to_numpy(np.int32)
        actual = []
        daily = []
        trades = []
        topics = basket.contexts(b)
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            out = ct.grid(
                keys,
                order,
                flags,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                b.size[1],
                np.asarray(WEIGHT),
            )
            values = pd.DataFrame(out.reshape(-1, 4), columns=bank.DAILY)
            values[["n", "w"]] = values[["n", "w"]].astype(int)
            values["win"] = values.w / values.n.replace(0, np.nan)
            perf = utility.annotate(pd.concat([grid, values], axis=1)).assign(
                begin=year
            )
            actual.append(perf)
            ids = np.unique(np.r_[primary.id, perf.nlargest(4, "combined").index])
            for i in ids:
                h, o = ct.verify(b, order, flags, topics, perf.loc[i], start, b.size[1])
                daily.append(h.assign(id=i, begin=year))
                if len(o):
                    trades.append(o.assign(id=i, begin=year))
            print(
                year,
                perf.loc[primary.index, bank.DAILY].round(5).values.tolist(),
                flush=True,
            )
    table(DIR / "scores.parquet", pd.concat(actual, ignore_index=True))
    table(DIR / "orders.parquet", pd.concat(trades, ignore_index=True))
    table(DIR / "daily.parquet", pd.concat(daily, ignore_index=True))
    dump(
        DIR / "audit.json",
        dict(
            trials=len(grid),
            controls=primary.id.to_list(),
            cutoffs=cuts,
            verified=len(daily),
            files={
                k: digest(DIR / k)
                for k in (
                    "layout.csv",
                    "scores.parquet",
                    "daily.parquet",
                    "orders.parquet",
                    "schedule.npz",
                )
            },
        ),
    )


if __name__ == "__main__":
    main()

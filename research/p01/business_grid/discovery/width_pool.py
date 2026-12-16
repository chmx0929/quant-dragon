"""以一组均线长度重算条件观察账户，先合并历史评分，再按月选择。"""

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    bank,
    basket,
    continuity as ct,
    period_bank as pb,
    regime as rg,
    smooth,
    utility,
    width_conditions as wc,
)
from .common import init, table, dump, digest
from ..settings import require

DEST = rg.DIR / "pool"
POOLS = (
    (9, "中位数"),
    (9, "均值"),
    (3, "中位数"),
    (3, "均值"),
    (5, "中位数"),
    (5, "均值"),
    (15, "中位数"),
    (15, "均值"),
    (1, "原始"),
    (9, "多数确认"),
)
VOTE = (0, 5, 3, 6)
PENALTIES = (0.0, 20.0, 60.0)
WEIGHTS = (0.5, 0.4, 0.6, 1.0)
GATES = (4, 0, 1)
SLICES = (480, 240, 720)


def pool(sub, n, method):
    if method == "中位数":
        return np.median(sub[:n], axis=0)
    if method == "均值":
        return np.mean(sub[:n], axis=0)
    require(method in ("原始", "多数确认"), "未知合并方法")
    return sub[0]


def votes(rank, schedules, needed):
    # 两个位置不区分，是否在前二即可。名单之外不能自行增补。
    lookup = (
        (schedules[:, :, None, :] == rank[None, None, :, :]).any(axis=1).sum(axis=0)
    )
    return np.where(lookup >= needed, rank, -1).astype(np.int16)


def source(early):
    base = rg.historical(early)
    n, size, _, extra = wc.measures(early, base[0])
    mask = wc.conditions(n[:15], size[:15], [0], 0, 1, extra)[:, 0, :]
    require(
        np.array_equal(mask[0], base[2][:, base[1].index("宽度上升")]), "原始条件漂移"
    )
    return (base[0], list(wc.WIDTHS[:15]), np.ascontiguousarray(mask.T), *base[3:])


def scores(past, current):
    offset = len(past[0]) if past else 0
    pts = ct.slices(current[0], "每月", offset)
    bundle = []
    flags = None
    for idx in range(-1, 15):
        spec = None if idx < 0 else (idx, False)
        joined = smooth.stitching(
            rg.shadow(past, spec) if past else None, rg.shadow(current, spec)
        )
        if idx < 0:
            flags = smooth.flags(joined, offset)
        bundle.append(rg.raw(joined, pts, offset))
    return np.asarray(bundle), pts, flags


def schedules(raw, pts, state, templates, shapes):
    choices = []
    grids = []
    end = len(state)
    counts = state[:, :9].sum(axis=1)
    for width, basis in product(SLICES, rg.BASIS):
        part = raw[:, rg.WINDOWS.index(width)]
        normal = rg.comparison(part[0], basis)[0]
        regular = rg.regular(normal, templates)
        main = rg.top(regular, shapes, 0.25, pts, end)
        comparisons = [rg.comparison(x, basis) for x in part[1:]]
        for penalty in PENALTIES:
            adjusted = np.stack(
                [rg.adjust(normal, x, n, penalty) for x, n in comparisons]
            )
            for n, method in POOLS:
                combined = pool(adjusted, n, method)
                order = rg.top(rg.regular(combined, templates), shapes, 0.25, pts, end)
                if method == "多数确认":
                    ranks = np.stack(
                        [
                            rg.top(rg.regular(x, templates), shapes, 0.25, pts, end)
                            for x in adjusted[:9]
                        ]
                    )
                    order = votes(order, ranks, 5)
                for gate in VOTE:
                    signal = state[:, 0] if not gate else counts >= gate
                    q = np.where(signal[None, :], main, order)
                    choices.append(
                        dict(
                            group=len(grids),
                            basis=basis,
                            window=width,
                            penalty=penalty,
                            spread=n,
                            merge=method,
                            votes=gate,
                        )
                    )
                    grids.append(q)
    return pd.DataFrame(choices), np.stack(grids)


def run(early):
    tic = perf_counter()
    folder = "past" if early else "recent"
    dest = DEST / folder
    previous = source(True) if not early else None
    current = source(early)
    raw, pts, flags = scores(previous, current)
    print(
        "inputs",
        folder,
        len(pts),
        raw.shape,
        round(perf_counter() - tic, 1),
        flush=True,
    )
    days = current[0]
    n = len(days)
    with pb.assets(early) as b:
        t = b.book.template.to_numpy()
        shape = pd.factorize(b.book.setup)[0]
        configs, order = schedules(raw, pts, current[2], t, shape)
        ctl = configs.query(
            "merge=='原始' and penalty==0 and window==480 and votes==0 and basis=='均值'"
        ).group.iloc[0]
        with np.load(rg.DIR / folder / "schedule.npz") as z:
            require(
                np.array_equal(z["order"][3686], order[ctl])
                and np.array_equal(flags, z["enabled"])
                and np.array_equal(days, z["days"]),
                "复现 R44232 失败",
            )
        checks = []
        for stop in (int(pts[11]) + 1, n - 110, n - 17):
            short = pts[pts < stop]
            grid = schedules(
                raw[:, :, : len(short)], short, current[2][:stop], t, shape
            )[1]
            require(np.array_equal(order[:, :, :stop], grid), "未来名单改写已知排名")
            checks.append(days[stop - 1])
        pairs = configs.merge(pd.DataFrame(dict(gate=GATES)), how="cross")
        layout = (
            pairs.merge(pd.DataFrame(dict(first=WEIGHTS)), how="cross")
            .rename_axis("id")
            .reset_index()
        )
        table(dest / "layout.csv", layout)
        np.savez_compressed(
            dest / "schedule.npz",
            order=order,
            enabled=flags,
            days=days,
            states=current[2],
        )
        years = range(2018, 2022) if early else range(2022, 2027)
        outcomes = []
        daily = []
        trades = []
        topics = basket.contexts(b)
        for year in years:
            start = max(0, b.stamp(str(year) + "0101") - 1)
            values = ct.grid(
                pairs[["group", "gate"]].to_numpy(np.int32),
                order,
                flags,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                n,
                np.asarray(WEIGHTS),
            ).reshape(-1, 4)
            f = pd.DataFrame(values, columns=bank.DAILY)
            f[["n", "w"]] = f[["n", "w"]].astype(int)
            f["win"] = f.w / f.n.replace(0, np.nan)
            scores0 = utility.annotate(pd.concat([layout, f], axis=1)).assign(
                begin=year
            )
            outcomes.append(scores0)
            for j in np.unique(
                np.r_[
                    0,
                    1,
                    int(ctl) * len(GATES) * len(WEIGHTS),
                    np.arange(10) * 4 * len(GATES) * len(WEIGHTS),
                    scores0.nlargest(3, "combined").index,
                    np.random.default_rng(year).integers(len(layout), size=4),
                ]
            ):
                h, o = ct.verify(b, order, flags, topics, scores0.loc[j], start, n)
                daily.append(h.assign(id=j, begin=year))
                if len(o):
                    trades.append(o.assign(id=j, begin=year))
            print(
                year,
                len(layout),
                values[0].round(4).tolist(),
                round(perf_counter() - tic, 1),
                flush=True,
            )
        table(dest / "scores.parquet", pd.concat(outcomes, ignore_index=True))
        table(dest / "daily.parquet", pd.concat(daily, ignore_index=True))
        table(dest / "orders.parquet", pd.concat(trades, ignore_index=True))
        dump(
            dest / "audit.json",
            dict(
                cuts=checks,
                settings=len(layout),
                checks=len(daily),
                files={
                    key: digest(dest / key)
                    for key in (
                        "layout.csv",
                        "scores.parquet",
                        "daily.parquet",
                        "orders.parquet",
                        "schedule.npz",
                    )
                },
            ),
        )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("--early", action="store_true")
    run(p.parse_args().early)


if __name__ == "__main__":
    main()

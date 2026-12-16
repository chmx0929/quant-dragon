"""同夜前六名、分散账户与独立样本。所有名次只读收盘的价格和已确认关系。"""

from dataclasses import replace
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from ..settings import require
from . import bank, basket, blend_grid as bg, cohorts, counter, gross
from .common import init, table, dump, digest

MAX = 6
SLOTS = (1, 2, 3, 4, 6, 8)
DEPTH = (1, 2, 3, 4, 6)
NAMES = (
    "年度三买点",
    "年度四买点",
    "均线动量",
    "均线收复",
    "超跌修复",
    "动量加速",
    "下影承接",
)


def prepare(a):
    q, series = counter.context(a, None)
    lab = counter.Laboratory(a, q)
    rule = next(counter.effects(q, len(a.names) - 1))
    dt = q.t.to_numpy() - a.begin
    js = q.j.to_numpy()
    proposals = []
    labels = []
    for k in range(MAX):
        picks, groups = counter.choose(series, rule)
        if k == 0:
            require(np.array_equal(picks, lab.ref), "第一名与原策略不同")
        else:
            require(not ((picks >= 0) & (proposals[-1] < 0)).any(), "出现断档名次")
        for previous in proposals:
            require(not ((picks >= 0) & (picks == previous)).any(), "同一买点名次重复")
        for r in range(len(picks)):
            rule.eligible[:, r] &= js != picks[r, dt]
        proposals.append(picks)
        labels.append(groups)
    candidates = np.concatenate(proposals)
    classes = np.concatenate(labels)
    b = lab.make(candidates, classes)
    require(np.array_equal(b.sold[:4], lab.sold), "第一名卖点不同")
    spec = pd.concat(
        [b.book.assign(place=r + 1) for r in range(MAX)], ignore_index=True
    )
    b = replace(b, book=spec)
    require(np.array_equal(basket.contexts(b), classes), "当天概念标签不同")
    return b, lab.design[1], classes


def layouts(order):
    specs = []
    programs = []

    def add(key, head, ranks, priority, by_place, capacity):
        code = order[key]
        width = (code[0] >= 0).sum()
        require(((code >= 0).sum(axis=1) == width).all(), "年内方案数量变动")
        rows = code[:, :width]
        picks = np.stack([rows + 4 * i for i in ranks], axis=1)
        if not by_place:
            picks = np.swapaxes(picks, 1, 2)
        full = np.full((rows.shape[0], 4 * MAX), -1, np.int16)
        full[:, : width * len(ranks)] = picks.reshape((len(rows), -1))
        i = len(programs)
        programs.append(full)
        for seats, kind, themes in product(capacity, [0, 1], [False, True]):
            if seats == 1 and (kind != 0 or themes):
                continue
            specs.append(
                dict(
                    key=i,
                    family=NAMES[key],
                    test=head,
                    ordering=priority,
                    depth=len(ranks),
                    lower=1 + min(ranks),
                    seats=seats,
                    kind=kind,
                    themes=themes,
                )
            )

    for idx in range(len(order)):
        for rank in range(MAX):
            add(idx, "独立名次", (rank,), "轮次", True, (1,))
        for depth in DEPTH:
            add(idx, "组合", range(depth), "轮次", True, SLOTS)
            if depth > 1 and idx < 3:
                add(idx, "组合", range(depth), "买点", False, SLOTS)
    frame = pd.DataFrame(specs)
    frame["id"] = frame.index
    return (
        frame,
        np.ascontiguousarray(np.stack(programs)),
        np.full((len(programs), max(SLOTS)), -1, np.int16),
    )


def history(b, design, classes):
    spec = design[0]
    full = basket.run_all(b, design, classes)
    selected = []
    prefix = []
    stats = []
    sets = {}
    for year in range(2022, 2027):
        stop = b.stamp(str(year + 1) + "0101")
        if year < 2026:
            truncated = basket.run_all(b, design, classes, stop=stop)
            require(
                all(
                    np.array_equal(current[:, :stop], short)
                    for current, short in zip(full, truncated, strict=True)
                ),
                "未来行情删除后账户有差异",
            )
            summary = bank.summarize(truncated)
            require(np.isfinite(summary.combined).all(), "无效组合排名")
            prefix.append(summary.assign(through=year, id=spec.index))
            for label, mask in [
                ("全部", spec.test.eq("组合")),
                ("分散", spec.seats.ge(2) & spec.depth.ge(2)),
                ("四仓起", spec.seats.ge(4) & spec.depth.ge(2)),
            ]:
                key = int(summary.loc[mask, "combined"].idxmax())
                selected.append(dict(through=year, selection=label, id=key))
        start = max(0, b.stamp(str(year) + "0101") - 1)
        bundle = (
            basket.run_all(b, design, classes, start=start) if year > 2022 else full
        )
        sets[year] = bundle
        stats.append(bank.summarize(bundle).assign(id=spec.index, begin=year))
    return (
        sets,
        pd.concat(prefix, ignore_index=True),
        pd.DataFrame(selected),
        pd.concat(stats, ignore_index=True),
    )


def main():
    init()
    dest = gross.DIR / "depth"
    begin = perf_counter()
    with bg.active("lagged"):
        a = cohorts.augment(bg.sources("lagged"))
        b, order, classes = prepare(a)
        design = layouts(order)
        frame = design[0]
        print("grid", len(frame), flush=True)
        sets, training, choices, results = history(b, design, classes)
        primary = frame.index[
            frame.family.eq("年度三买点")
            & frame.depth.eq(2)
            & frame.kind.eq(1)
            & frame.ordering.eq("轮次")
            & frame.themes
            & frame.seats.eq(4)
        ].item()
        original = frame.index[
            frame.family.eq("年度三买点")
            & frame.test.eq("组合")
            & frame.seats.eq(1)
            & frame.depth.eq(1)
        ].item()
        anchor = results[results.id.eq(original)]
        control = pd.read_csv(
            gross.DIR / "duo/comparison.csv", float_precision="round_trip"
        )
        ref = control[control.algo.eq("年度三买点")].sort_values("begin")
        require(
            all(
                np.allclose(anchor[key], ref[key], atol=1.0e-11, rtol=1.0e-11)
                for key in gross.METRICS
            ),
            "年度三买点第一名复核失败",
        )
        inspect = set(
            [primary, original, *choices.id, *frame.index[frame.test == "独立名次"]]
        )
        inspect.update(np.random.default_rng(11929).integers(len(frame), size=30))
        orders = []
        paths = []
        for year, bundle in sets.items():
            start = max(0, b.stamp(str(year) + "0101") - 1)
            for key in sorted(inspect):
                q = basket.verify(b, design, classes, key, start, b.size[1])
                if len(q):
                    q["place"] = b.book.loc[q.expert, "place"].to_numpy()
                    orders.append(q.assign(id=key, begin=year))
                paths.append(
                    pd.DataFrame(
                        dict(
                            day=b.dates[start:],
                            id=key,
                            begin=year,
                            nav=bundle[0][key],
                            n=bundle[1][key],
                            w=bundle[2][key],
                        )
                    )
                )
            print(year, len(inspect), round(perf_counter() - begin, 1), flush=True)
        table(dest / "grid.csv", frame)
        table(dest / "training.csv", training)
        table(dest / "choice.csv", choices)
        table(
            dest / "results.csv", results.merge(frame, on="id", validate="many_to_one")
        )
        table(dest / "orders.parquet", pd.concat(orders, ignore_index=True))
        table(dest / "daily.parquet", pd.concat(paths, ignore_index=True))
        np.savez_compressed(
            dest / "proposals.npz",
            proposals=b.picks,
            concept=classes,
            preferences=design[1],
        )
        files = [
            "grid.csv",
            "training.csv",
            "choice.csv",
            "results.csv",
            "orders.parquet",
            "daily.parquet",
            "proposals.npz",
        ]
        dump(
            dest / "check.json",
            dict(
                primary=int(primary),
                original=int(original),
                total=len(frame),
                checked=len(inspect) * 5,
                hashes={f: digest(dest / f) for f in files},
            ),
        )
        print(
            results[results.id.eq(primary)][["begin", "n", "win", "equity", "dd"]]
            .round(5)
            .to_string(index=False),
            flush=True,
        )


if __name__ == "__main__":
    main()

"""两层时间序列验证。从历史模拟结果自动选择双仓方法，再按其当时已知的名单发出信号。"""

from itertools import product
from time import perf_counter
import argparse
import gc
import json
import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    basket,
    consensus,
    continuity as ct,
    guarded,
    period_bank as pb,
    rank_slots as slots,
    smooth,
    utility,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = guarded.DIR / "nested"
DIFFER = ("cycle", "window", "basis", "shrink", "gate", "threshold", "margin", "retain")
METHODS = ("多窗平均", "多窗最弱", "最近两年", "起始至今")
RATIOS = (0.5, 0.0, 1.0)
SOURCES = ("合并", "S", "C")
TIMES = ("每年", "冻结", "每月", "每季", "半年", "锁至2024")
YEARS = range(2022, 2027)


def read(path, name):
    anchor = json.loads((path / "audit.json").read_bytes())
    file = path / name
    require(digest(file) == anchor["files"][name], "输入命名或内容变更 " + str(path))
    return file


def plans(early):
    paths = [smooth.directory(early), ct.DIR / ("past" if early else "recent")]
    pieces = []
    shifts = 0
    streams = []
    flags = days = None
    for name, folder in zip(("S", "C"), paths, strict=True):
        q = pd.read_csv(read(folder, "layout.csv"))
        if name == "S":
            valid = q.design == 0
            q = q[valid].copy()
            q["threshold"] = "不限"
            q["margin"] = 0.0
            q["retain"] = False
            require(
                len(q) == 15120
                and q.seats.eq(2).all()
                and q.width.eq(2).all()
                and q.kind.eq(2).all()
                and not q.themes.any(),
                "S 范围变化",
            )
        else:
            q = q[q["first"] == 0.5].copy()
            require(len(q) == 25920, "C 范围变化")
            q["threshold"] = np.where(
                q.criterion == "不限", "不限", q.criterion + q.floor.astype(str)
            )
        with np.load(read(folder, "schedule.npz")) as src:
            order = src["order"][:, :2].copy()
            if days is not None:
                require(
                    np.array_equal(days, src["days"])
                    and np.array_equal(flags, src["enabled"]),
                    "底层日期或观察账户不同",
                )
            days, flags = src["days"], src["enabled"]
        q["kind"] = name
        q["group"] += shifts
        shifts += len(order)
        streams.append(order)
        cols = ["kind", "id", "group", *DIFFER]
        if not early:
            z = pd.read_csv(
                read(
                    (smooth.directory(True) if name == "S" else ct.DIR / "past"),
                    "layout.csv",
                )
            )
            require(
                all(
                    np.array_equal(z.loc[q.id, c], q[c])
                    for c in ("cycle", "window", "basis", "shrink", "gate")
                ),
                "前后规则号不符",
            )
        pieces.append(q[cols])
    settings = pd.concat(pieces, ignore_index=True)
    assignment = np.concatenate(streams)
    settings["canonical"] = settings.groupby(list(DIFFER), sort=False).ngroup()
    settings["keep"] = ~settings.duplicated(list(DIFFER))
    # 只按事前相同的参数合并。实际轨迹用于验证等价性，绝不据此决定去重。
    prefix = settings[settings.keep].set_index("canonical")
    duplicate = settings[~settings.keep]
    require(
        len(duplicate) > 0
        and duplicate.kind.eq("C").all()
        and np.array_equal(
            assignment[duplicate.group],
            assignment[prefix.loc[duplicate.canonical, "group"]],
        ),
        "同参数策略不等价",
    )
    return settings, assignment, flags, days, paths


@njit(cache=True, parallel=True)
def candidates(keys, order, enabled, picks, sold, opening, mark, first, end):
    shape = (len(keys), end - first)
    nav = np.empty(shape, np.float64)
    closed = np.empty(shape, np.int16)
    wins = np.empty_like(closed)
    for i in prange(len(keys)):
        group, gate = keys[i]
        matrix, n, w = ct.two(
            order[group], enabled[gate], picks, sold, opening, mark, first, end, False
        )
        nav[i] = (matrix[0] + matrix[1]) / 2.0
        closed[i] = n
        wins[i] = w
    return nav, closed, wins


def build(early):
    tic = perf_counter()
    init()
    dest = DIR / ("past" if early else "recent")
    settings, order, active, days, paths = plans(early)
    table(dest / "pool.csv", settings)
    year = 2018 if early else 2022
    with pb.assets(early) as b:
        require(np.array_equal(days, b.dates), "日历变更")
        first = max(0, b.stamp(str(year) + "0101") - 1)
        keys = settings[["group", "gate"]].to_numpy(np.int32)
        nav, n, w = candidates(
            keys, order, active, b.picks, b.sold, b.opening, b.mark, first, b.size[1]
        )
        score = bank.summarize((nav, n, w))
        print(
            "accounts",
            early,
            nav.shape,
            int(settings.keep.sum()),
            round(perf_counter() - tic, 2),
            flush=True,
        )
        for name, src in zip(("S", "C"), paths, strict=True):
            ids = settings[settings.kind == name]
            ref = pd.read_parquet(
                read(src, "scores.parquet"), filters=[("begin", "=", year)]
            ).set_index("id")
            require(
                np.allclose(
                    score.loc[ids.index, bank.DAILY],
                    ref.loc[ids.id, bank.DAILY],
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "重建观察账户未对齐 " + name,
            )
        table(dest / "summary.parquet", pd.concat([settings, score], axis=1))
        np.savez_compressed(dest / "accounts.npz", nav=nav, n=n, w=w, days=days[first:])
        np.savez_compressed(
            dest / "schedule.npz", order=order, enabled=active, days=days
        )
        dump(
            dest / "audit.json",
            dict(
                first=b.dates[first],
                total=len(keys),
                distinct=int(settings.keep.sum()),
                files={
                    k: digest(dest / k)
                    for k in (
                        "pool.csv",
                        "accounts.npz",
                        "summary.parquet",
                        "schedule.npz",
                    )
                },
            ),
        )
        print("checked", year, round(perf_counter() - tic, 2), flush=True)


def load_accounts():
    parts = []
    paths = [DIR / "past", DIR / "recent"]
    c = pd.read_csv(read(paths[1], "pool.csv"))
    d = pd.read_csv(read(paths[0], "pool.csv"))
    require(c.equals(d), "观察期参数漂移")
    dates = []
    for path in paths:
        with np.load(read(path, "accounts.npz")) as src:
            dates.append(src["days"])
            parts.append(tuple(src[name] for name in ("nav", "n", "w")))
    require(
        dates[0][-1] == "20211231" and dates[1][0] == "20220104", "预热与测评起点错位"
    )
    return c, dates[0], dates[1], smooth.stitching([parts[0]], [parts[1]])[0]


def dimensions(settings):
    groups = []
    for kind, part in settings.groupby("kind", sort=False):
        axes = []
        for col in DIFFER:
            if part[col].nunique() <= 1:
                continue
            other = [key for key in DIFFER if key != col]
            ids = part.groupby(other, sort=False).ngroup().to_numpy(np.int32)
            axes.append((col, ids))
        groups.append((kind, part.index.to_numpy(), axes))
    return groups


def spans(values):
    finite = np.isfinite(values[:, :3]).all(axis=1)
    first = values[:, :3].copy()
    first[~finite] = np.nan
    return np.column_stack(
        [first.mean(axis=1), first.min(axis=1), values[:, 1], values[:, 3]]
    )


def metrics(history, end):
    data = []
    for gap in (240, 480, 960, end):
        start = end - gap
        require(start >= 0, "观察不足")
        a = pd.DataFrame(bank.observe(*history, start, end), columns=bank.DAILY)
        k = utility.frame(a)[:, 0]
        k[k <= -1.0e7] = np.nan
        data.append(k)
    return spans(np.column_stack(data))


def local(values, groups):
    out = np.zeros_like(values)
    for _, indices, axes in groups:
        scores = pd.DataFrame(values[indices])
        for _, ids in axes:
            out[indices] += (
                scores.groupby(ids, sort=False).transform("median").to_numpy()
            )
        out[indices] /= len(axes)
    return out


def selectors(settings):
    return [
        (
            source,
            (settings.keep if source == "合并" else settings.kind == source).to_numpy(),
        )
        for source in SOURCES
    ]


def winners(raw, neighbors, domains):
    rows = []
    for (axis, method), ratio, (source, eligible) in product(
        enumerate(METHODS), RATIOS, domains
    ):
        x, y = raw[:, axis], neighbors[:, axis]
        grade = (1 - ratio) * x + ratio * y
        valid = eligible & np.isfinite(grade)
        k = (
            int(np.argmax(np.where(valid, np.round(grade, 12), -np.inf)))
            if valid.any()
            else -1
        )

        def selected(series):
            return float(series[k]) if k >= 0 else np.nan

        rows.append(
            dict(
                selector=len(rows),
                method=method,
                ratio=ratio,
                source=source,
                row=k,
                actual=selected(x),
                neighbor=selected(y),
                grade=selected(grade),
                eligible=int(valid.sum()),
            )
        )
    return pd.DataFrame(rows)


def boundary(dates, when):
    if when == "冻结":
        return np.array([0])
    if when == "锁至2024":
        return np.array([list(dates).index("20241231")])
    return np.r_[0, consensus.calendar(dates, when, warmed=True)]


def routes(rankings, dates):
    trade = {}
    groups = []
    updates = []
    for s in rankings.selector.unique():
        subset = rankings.loc[rankings.selector == s].set_index("t")
        keys = subset.iloc[0][["method", "ratio", "source"]].to_dict()
        for when in TIMES:
            id_ = len(groups)
            groups.append(dict(model=id_, selector=s, when=when, **keys))
            starts = boundary(dates, when)
            ends = np.r_[starts[1:], len(dates)]
            trade[id_] = np.full(len(dates), -1, np.int32)
            for first, end in zip(starts, ends, strict=True):
                record = subset.loc[first].to_dict()
                trade[id_][first:end] = int(record["row"])
                updates.append(
                    dict(
                        model=id_,
                        when=when,
                        t=first,
                        next_cut=dates[end] if end < len(dates) else "",
                        **record,
                    )
                )
    return pd.DataFrame(groups), pd.DataFrame(updates), np.array(list(trade.values()))


def select():
    tic = perf_counter()
    settings, prior, days, history = load_accounts()
    groups = dimensions(settings)
    print(
        "methods",
        len(settings),
        [(k, len(ix), len(axes)) for k, ix, axes in groups],
        flush=True,
    )
    rows = []
    for i, t in enumerate(boundary(days, "每月")):
        end = len(prior) + (t + 1 if t else 0)
        cutoff = days[t] if t else prior[-1]
        values = metrics(history, end)
        rank = winners(values, local(values, groups), selectors(settings))
        rows.append(rank.assign(t=t, signal=days[t], cutoff=cutoff, end=end))
        if i % 6 == 0:
            print(
                cutoff,
                rank.iloc[0].to_dict(),
                round(perf_counter() - tic, 2),
                flush=True,
            )
    ranks = pd.concat(rows, ignore_index=True)
    for key in ("kind", "id"):
        ranks[key] = ranks.row.map(settings[key])
    models, updates, schedule = routes(ranks, days)
    table(DIR / "models.csv", models)
    table(DIR / "ranks.csv", ranks)
    table(DIR / "updates.csv", updates)
    np.savez_compressed(DIR / "selected.npz", schedule=schedule, days=days)
    dump(
        DIR / "audit.json",
        dict(
            methods=len(settings),
            unique=int(settings.keep.sum()),
            runs=len(models),
            ranking_dates=len(rows),
            files={
                k: digest(DIR / k)
                for k in ("models.csv", "ranks.csv", "updates.csv", "selected.npz")
            },
        ),
    )
    print(
        len(ranks),
        len(updates),
        len(schedule),
        round(perf_counter() - tic, 2),
        flush=True,
    )


def direct(history, end):
    from .smooth_review import normalized

    out = []
    for i in range(0, len(history[0]), 512):
        block = tuple(a[i : i + 512, :end] for a in history)
        scores = np.array(
            [normalized(block, end - span, end) for span in (240, 480, 960, end)]
        ).T
        out.append(
            np.stack(
                [
                    np.sum(scores[:, :3] / 3.0, axis=1),
                    np.min(scores[:, :3], axis=1),
                    scores[:, 1],
                    scores[:, -1],
                ],
                axis=1,
            )
        )
    return np.concatenate(out)


def explicit(settings, raw, selected):
    features = np.column_stack([pd.factorize(settings[k])[0] for k in DIFFER])
    family = settings.kind.to_numpy()
    tested = set()
    for winner in selected.itertuples():
        i = winner.row
        index = METHODS.index(winner.method)
        if i == -1 or (i, index) in tested:
            continue
        mask = family == family[i]
        partial = features[mask]
        sample = raw[mask, index]
        me = features[i]
        axis = []
        for j in range(len(DIFFER)):
            if partial[:, j].min() == partial[:, j].max():
                continue
            ok = np.delete(partial != me, j, axis=1).sum(axis=1) == 0
            axis.append(np.nanmedian(sample[ok]))
        require(
            abs(winner.neighbor - np.mean(axis)) < 1.0e-10, "独立枚举邻居与分组法不同"
        )
        tested.add((i, index))
    return len(tested)


def verify():
    settings, prior, days, history = load_accounts()
    groups = dimensions(settings)
    ranks = pd.read_csv(read(DIR, "ranks.csv"), dtype={"cutoff": str, "signal": str})
    checks = []
    fields = ["grade", "actual", "neighbor"]
    calendar = np.r_[prior, days]
    for t in np.r_[boundary(days, "每年"), boundary(days, "每月")[-1]]:
        cutoff = days[t] if t else prior[-1]
        end = np.searchsorted(calendar, cutoff, side="right")
        snap = tuple(x[:, :end] for x in history)
        observed = metrics(snap, end)
        raw = direct(snap, end)
        require(
            np.allclose(raw, observed, atol=1.0e-10, rtol=1.0e-10, equal_nan=True),
            "独立窗口统计与快速法不同",
        )
        recomputed = winners(observed, local(observed, groups), selectors(settings))
        frozen = ranks[ranks.t == t].sort_values("selector").reset_index(drop=True)
        require(
            frozen.cutoff.eq(cutoff).all()
            and frozen.end.eq(end).all()
            and np.array_equal(recomputed.row, frozen.row)
            and np.allclose(
                recomputed[fields],
                frozen[fields],
                rtol=1e-12,
                atol=1e-12,
                equal_nan=True,
            ),
            "删除未来后选择变化",
        )
        details = explicit(settings, raw, frozen)
        checks.append(
            dict(
                cutoff=cutoff,
                anchors=details,
                rows=len(settings),
                choices=len(frozen),
                error=float(np.nanmax(np.abs(raw - observed))),
            )
        )
        print(checks[-1], flush=True)
    table(DIR / "prefix.csv", pd.DataFrame(checks))


def assign(path, settings, order, enabled):
    n = path.shape[1]
    result = np.full((len(path), 2, n), -1, np.int16)
    times = np.arange(n)
    for index, values in enumerate(path):
        targets = settings.iloc[np.maximum(values, 0)]
        gate = targets.gate.to_numpy()
        for slot in range(2):
            rule = order[targets.group.to_numpy(), slot, times]
            active = (
                (values >= 0) & (rule >= 0) & enabled[gate, np.maximum(rule, 0), times]
            )
            result[index, slot] = np.where(active, rule, -1)
    return result


def applied():
    settings = pd.read_csv(read(DIR / "recent", "pool.csv"))
    policies = pd.read_csv(read(DIR, "models.csv"))
    with (
        np.load(read(DIR / "recent", "schedule.npz")) as src,
        np.load(read(DIR, "selected.npz")) as key,
    ):
        require(np.array_equal(src["days"], key["days"]), "模拟和应用日历不符")
        plans = assign(key["schedule"], settings, src["order"], src["enabled"])
        return policies, plans, key["days"]


def replay():
    clock = perf_counter()
    policies, plans, days = applied()
    controls = pd.read_csv(guarded.DIR / "fixed/controls.csv")
    controls = utility.annotate(controls.loc[controls.algo == "online"]).set_index(
        "begin"
    )
    data = []
    orders = []
    histories = []
    with pb.assets(False) as b:
        require(np.array_equal(b.dates, days), "参照账户日期变化")
        cfg = slots.designs().iloc[0]
        topics = basket.contexts(b)
        all_on = np.ones_like(b.picks, dtype=bool)
        batches = np.column_stack([policies.model, np.zeros(len(plans))]).astype(
            np.int32
        )
        for start in YEARS:
            ix = 0 if start == 2022 else b.stamp(str(start) + "0101") - 1
            stop = len(days)
            keep = (policies.when != "锁至2024") | (start >= 2025)
            batch = candidates(
                batches,
                plans,
                all_on[None],
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                ix,
                stop,
            )
            stats = bank.summarize(batch)
            grid = pd.concat([policies, stats], axis=1)[keep].copy()
            for name in utility.CHOICES:
                grid["delta_" + name] = grid[name] - controls.loc[start, name]
            data.append(grid.assign(begin=start))
            special = sorted(
                set(grid.index[grid.selector == 0]).union(
                    grid.nlargest(7, "combined").index,
                    *[f.nlargest(1, "combined").index for _, f in grid.groupby("when")],
                )
            )
            for index in special:
                day, tx = slots.verify(b, plans[index], all_on, topics, cfg, ix, stop)
                require(
                    np.allclose(batch[0][index], day.nav, rtol=1.0e-10, atol=1.0e-10)
                    and np.array_equal(batch[1][index], day.n)
                    and np.array_equal(batch[2][index], day.w),
                    "独立账户回放不符",
                )
                histories.append(day.assign(model=index, begin=start))
                if len(tx):
                    orders.append(tx.assign(model=index, begin=start))
            print(
                start,
                "main",
                grid.iloc[0][
                    ["n", "w", "equity", "dd", "combined", "delta_combined"]
                ].to_dict(),
                "ahead",
                int((grid.delta_combined > 0).sum()),
                "checked",
                len(special),
                round(perf_counter() - clock, 2),
                flush=True,
            )
    results = pd.concat(data, ignore_index=True)
    table(DIR / "performance.csv", results)
    table(DIR / "orders.parquet", pd.concat(orders, ignore_index=True))
    table(DIR / "daily.parquet", pd.concat(histories, ignore_index=True))
    dump(
        DIR / "verified.json",
        dict(
            periods=len(results),
            checked=len(histories),
            files={
                k: digest(DIR / k)
                for k in (
                    "performance.csv",
                    "orders.parquet",
                    "daily.parquet",
                    "prefix.csv",
                )
            },
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["build", "selection", "verify", "replay"])
    opts = parser.parse_args()
    init()
    if opts.task == "build":
        for early in (True, False):
            build(early)
            gc.collect()
    elif opts.task == "selection":
        select()
    elif opts.task == "verify":
        verify()
    else:
        replay()


if __name__ == "__main__":
    main()

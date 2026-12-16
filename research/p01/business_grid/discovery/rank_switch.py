"""以月末当时已知的名次比较选取下一段时间使用的单仓。"""

import argparse
from itertools import product
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange

from . import (
    bank,
    committee_ties as ties,
    consensus,
    nested,
    period_bank as pb,
    rank_records as rec,
    single_rank as sr,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = sr.DIR / "switch"
BASE = ("r44232", "r44664", "r44236", "c105", "c6405", "s510", "r5208", "r0")
RULES = (
    (50, 50),
    (52, 48),
    (55, 45),
    (60, 40),
    (55, 55),
    (60, 60),
    (45, 45),
    (40, 40),
    (52, 52),
    (48, 48),
)
FREQ = ("每月", "每季", "半年", "每年")
LAGS = (0, 1)


def triggers(ratios, pts, n, upper, lower, lag):
    require(pts[0] == 0 and np.all(np.diff(pts) > 0) and upper >= lower, "切换边界有误")
    state = np.zeros(len(ratios), bool)
    masks = []
    for j in range(len(pts)):
        x = ratios[:, j] * 100.0
        state = np.isfinite(x) & ((x > upper) | (state & (x > lower)))
        masks.append(state.copy())
    times = pts.copy()
    times[1:] += lag
    require(times[-1] <= n, "切换发生在历史之后")
    return np.repeat(np.stack(masks, axis=1), np.diff(np.r_[times, n]), axis=1)


def dates(early):
    name = "past" if early else "recent"
    with np.load(nested.read(sr.DIR / name, "sample.npz")) as f:
        days = f["days"]
        key = f["names"].tolist()
        matrix = f["order"]
    a = days.searchsorted("20180101")
    start = max(0, a - 1) if early else 0
    paths = np.asarray(
        [
            [matrix[key.index(label + "_" + str(k)), start:] for k in (1, 2)]
            for label in BASE
        ]
    )
    return days[start:], paths, start


def calendar(early, days):
    q = pd.read_csv(
        nested.read(rec.DIR, "fractions.csv"),
        dtype={"signal": str, "cutoff": str},
        keep_default_na=False,
        na_values=[""],
    )
    pts, _ = rec.calendar(days, 0)
    use = q[q.signal.isin(days[pts])].copy()
    rates = []
    design = []
    for width, minimum in product((*rec.LENGTHS, -1), rec.MINIMA):
        chosen = use[use.width.eq(width) & use.minimum.eq(minimum)]
        require(np.array_equal(days[pts], chosen.signal), "名次比例日期错误")
        for group in rec.LABELS:
            design.append(dict(width=width, minimum=minimum, source=group))
            rates.append(chosen[group].to_numpy(float))
    with np.load(nested.read(rec.DIR, "marks.npz")) as f:
        months = f["signal"]
        indices = months.searchsorted(days[pts])
        require(np.array_equal(months[indices], days[pts]), "观察名单日期变化")
        metadata = pd.read_csv(nested.read(rec.DIR, "methods.csv"))
        wanted = (
            metadata.reset_index().set_index("plan").loc[list(BASE), "index"].to_numpy()
        )
        records = f["values"][:, wanted][:, :, indices]
    value = rec.scores(records)
    self_values = []
    for i, width in enumerate((*rec.LENGTHS, -1)):
        if width == -1:
            score = value[:, :, :, :3].mean(axis=-1)
            count = records[:, :, :, :3, 0].min(axis=-1)
        else:
            score = value[:, :, :, i]
            count = records[:, :, :, i, 0]
        change = score[1] - score[0]
        for minimum in rec.MINIMA:
            accept = np.isfinite(change) & (count >= minimum).all(axis=0)
            self_values.append(
                np.where(
                    accept,
                    np.where(np.abs(change) < 1e-10, 0.5, (change > 0).astype(float)),
                    np.nan,
                )
            )
            design.append(dict(width=width, minimum=minimum, source="自身"))
    info = pd.DataFrame(design)
    ratios = np.stack(rates)
    individual = np.stack(self_values, axis=1)
    require(len(info) == len(ratios) + len(individual[0]), "自身历史错位")
    return info, pts, ratios, individual


def schedules(days, pts, values, individual, info):
    settings = []
    choices = []
    local = []
    indices = np.arange(len(days))
    for freq in FREQ:
        dates = np.unique(np.r_[0, consensus.calendar(days, freq, warmed=True)])
        at = pts.searchsorted(dates)
        require(np.array_equal(pts[at], dates), "非月末时点")
        sample = np.vstack([values, individual.reshape(-1, len(pts))])[:, at]
        for (upper, lower), lag in product(RULES, LAGS):
            label = info.assign(cycle=freq, up=upper, down=lower, lag=lag)
            action = triggers(sample, dates, len(days), upper, lower, lag)
            settings.append(label)
            choices.append(action[: len(values)])
            local.append(action[len(values) :].reshape(len(BASE), -1, len(days)))
    blocks = np.stack(choices, axis=1)
    special = np.stack(local, axis=2)
    all0 = pd.concat(settings, ignore_index=True)
    fixed = pd.DataFrame(
        [
            dict(source=s, cycle="固定", width=0, minimum=0, up=0, down=0, lag=0)
            for s in ["第一", "第二"]
        ]
    )
    f = pd.concat([all0, fixed], ignore_index=True).rename_axis("switch").reset_index()
    masks = []
    for i in range(len(BASE)):
        data = (
            np.concatenate((blocks, special[i]), axis=0)
            .transpose(1, 0, 2)
            .reshape(-1, len(days))
        )
        masks.append(
            np.vstack([data, np.zeros(len(indices), bool), np.ones(len(indices), bool)])
        )
    full = (
        f.merge(pd.DataFrame(dict(plan=BASE)), how="cross")
        .rename_axis("id")
        .reset_index()
    )
    return full, np.stack(masks)


@njit(cache=True, parallel=True)
def arrange(masks, plans):
    n = len(plans)
    length = plans.shape[2]
    route = np.empty((n * masks.shape[1], length), np.int16)
    for i in prange(len(route)):
        at = i % n
        shift = i // n
        for t in range(length):
            route[i, t] = plans[at, 1 if masks[at, shift, t] else 0, t]
    return route


def validate(days, pts, values, masks):
    # 以未展开的月度向量，独立按当天时点核对主开关。
    position = 0
    expected = False
    for t in range(len(days)):
        if position < len(pts) and pts[position] == t:
            expected = bool(values[0, position] > 0.5)
            position += 1
        require((masks[:, 0, t] == expected).all(), "月末时点偏差")
    return pd.DataFrame(
        dict(day=days, second=masks[0, 0], update=np.isin(np.arange(len(days)), pts))
    )


def simulate(b, route, layout, first, years, comparison):
    daily = []
    orders = []
    records = []
    for year in years:
        start = max(0, b.stamp(str(year) + "0101") - 1)
        stop = b.size[1]
        positions = route
        if first:
            positions = np.pad(route, ((0, 0), (first, 0)), constant_values=-1)
        raw = ties.scores(positions, b.picks, b.sold, b.opening, b.mark, start, stop)
        frame = pd.DataFrame(raw, columns=bank.DAILY)
        frame[["n", "w"]] = frame[["n", "w"]].astype(int)
        frame["win"] = frame.w / frame.n.replace(0, np.nan)
        frame = utility.annotate(pd.concat([layout, frame], axis=1)).assign(begin=year)
        records.append(frame)
        for j in (1, 2):
            target = frame[frame.source.eq("第一" if j == 1 else "第二")].set_index(
                "plan"
            )
            original = comparison[
                (comparison["rank"] == j) & (comparison.begin == year)
            ].set_index("plan")
            require(
                np.allclose(
                    target.loc[list(BASE), bank.DAILY],
                    original.loc[list(BASE), bank.DAILY],
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "名次基准不符",
            )
        ids = np.unique(
            np.r_[
                np.arange(8),
                frame.nlargest(3, "combined").index,
                frame.sample(n=5, random_state=year + 80).index,
            ]
        )
        h, o = sr.inspect(
            b,
            positions,
            frame.assign(method=np.arange(len(frame)), rank=0),
            ids,
            start,
            stop,
        )
        daily.append(h)
        orders.append(o)
        print(year, len(frame), np.round(raw[0], 4).tolist(), flush=True)
    return (
        pd.concat(records, ignore_index=True),
        pd.concat(daily, ignore_index=True),
        pd.concat(orders, ignore_index=True),
    )


def all_methods(b, early, signal, first, years, dest):
    raw, order, flags, dates0 = sr.schedules(early)
    q = raw[~raw.keep_slot]
    require(np.array_equal(dates0[first:], signal.day), "全量日历不符")
    keys = q[["group", "gate"]].to_numpy(np.int32)
    a = sr.prepare(keys, order, flags, 0)
    c = sr.prepare(keys, order, flags, 1)
    a[:, first:] = np.where(signal.second.to_numpy(), c[:, first:], a[:, first:])
    frames = []
    for year in years:
        start = max(0, b.stamp(str(year) + "0101") - 1)
        results = sr.score(b, a, start, b.size[1])
        frames.append(
            pd.concat([q.reset_index(drop=True), results], axis=1).assign(begin=year)
        )
    z = pd.concat(frames, ignore_index=True)
    table(dest / "population.parquet", z)
    return z


def run(early):
    tic = perf_counter()
    name = "past" if early else "recent"
    dest = DIR / name
    days, plans, first = dates(early)
    info, pts, ordinary, local = calendar(early, days)
    settings, mask = schedules(days, pts, ordinary, local, info)
    times = validate(days, pts, ordinary, mask)
    order = arrange(mask, plans)
    table(dest / "layout.csv", settings)
    table(dest / "signal.csv", times)
    for stop in (len(days) // 2, len(days) - 57, len(days) - 9):
        # 月末因实际交易日历预先可知，保留真实换月点只去掉未来观察结果。
        existing = pts[pts < stop]
        cut = triggers(ordinary[:1, : len(existing)], existing, stop, 50, 50, 0)
        require(np.array_equal(cut[0], mask[0, 0, :stop]), "前缀调用不符")
    np.savez_compressed(
        dest / "schedule.npz",
        order=order,
        days=days,
        first=first,
        second=np.packbits(mask, axis=-1),
    )
    print(
        "generated",
        len(order),
        int(times.second.sum()),
        round(perf_counter() - tic, 1),
        flush=True,
    )
    years = range(2018, 2022) if early else range(2022, 2027)
    reference = pd.read_csv(nested.read(sr.DIR / name, "comparison.csv"))
    with pb.assets(early) as b:
        scores, hist, lines = simulate(b, order, settings, first, years, reference)
        breadth = all_methods(b, early, times, first, years, dest)
        subset = scores[scores.id.lt(len(BASE))].set_index(["plan", "begin"])
        require(
            np.allclose(
                subset[bank.DAILY],
                breadth.set_index(["plan", "begin"]).loc[subset.index, bank.DAILY],
                atol=1e-10,
                rtol=1e-10,
            ),
            "全量与小组不符",
        )
    table(dest / "scores.parquet", scores)
    table(dest / "daily.parquet", hist)
    table(dest / "orders.parquet", lines)
    dump(
        dest / "audit.json",
        dict(
            settings=len(settings),
            count=len(breadth),
            files={
                s: digest(dest / s)
                for s in (
                    "schedule.npz",
                    "layout.csv",
                    "signal.csv",
                    "population.parquet",
                    "scores.parquet",
                    "daily.parquet",
                    "orders.parquet",
                )
            },
        ),
    )
    print("done", round(perf_counter() - tic, 1), flush=True)


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("--early", action="store_true")
    run(p.parse_args().early)


if __name__ == "__main__":
    main()

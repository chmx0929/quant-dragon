"""以收盘时已知的二分类市场状态更新和调用独立名单。"""

from itertools import product
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from . import (
    bank,
    basket,
    continuity as ct,
    guarded,
    nominal,
    period_bank as pb,
    smooth,
    utility,
)
from ..settings import require
from .common import init, dump, table, digest

DIR = guarded.DIR / "regime"
WINDOWS = (480, 240, 720)
SOFT = (20.0, 0.0, 60.0)
BASIS = ("均值", "最低")
MARGIN = (0.25, 0.0)
GATES = (4, 0, 1)
FRACTIONS = (0.5, 0.4, 0.6, 1.0)
OPTIONS = ("双边", "仅正侧", "仅反侧", "延迟一日", "只开正侧", "只开反侧")


def breadth(p, dates, width=20):
    """股价精确到分，复权因子精确到万分位。整数分子比较排除等价误差。"""
    idx = np.array([p.pos[str(day)] for day in dates], dtype=np.int32)
    require(idx[0] > width and (np.diff(idx) == 1).all(), "宽度起点不足或日期不连续")
    take = np.r_[idx[0] - 1, idx]
    end = int(idx[-1]) + 1

    def scale(x, f):
        values = np.where(np.isfinite(x[:end]), x[:end] * f, 0.0)
        rounded = np.rint(values)
        require(np.max(abs(values - rounded)) < 1.0e-5, "复权或报价精度变化")
        return rounded.astype(np.int64)

    money = scale(p.close, 100) * scale(p.factor, 10000)
    require(
        int(money.max()) * end * max(1, width) < np.iinfo(np.int64).max, "整数窗口越界"
    )
    accumulated = np.cumsum(money, axis=0)
    have = np.cumsum(money > 0, axis=0)
    total = accumulated[take - 1] - accumulated[take - width - 1]
    complete = (have[take - 1] - have[take - width - 1]) == width
    valid = p.available[take] & p.bounded[take] & np.isfinite(p.ret[take])
    high = (valid & complete & (money[take] * width > total)).sum(axis=1)
    denominator = valid.sum(axis=1)
    require((denominator > 0).all(), "无效的宽度分母")
    healthy = 2 * high[1:] >= denominator[1:]
    more = high[1:] * denominator[:-1] > high[:-1] * denominator[1:]
    return healthy, more


def exact_states(p, dates, frame):
    current = frame.copy()
    healthy, more = breadth(p, dates)
    current["半数站上20日线"] = healthy
    current["低位修复"] = ~healthy & current["日内半数上涨"]
    current["强中回落"] = healthy & ~current["日内半数上涨"]
    current["宽度上升"] = more
    return current


def historical(early):
    path = guarded.DIR / "switch" / ("early_menu" if early else "technical")
    with np.load(path / "outcomes.npz") as src:
        opening, mark = src["opening"], src["mark"]
    days = pd.read_csv(path / "states.csv", dtype={"day": str})
    x = days.pop("day").to_numpy(dtype=str)
    from . import prior_features, warmup
    from ..peers import load_panel

    p = prior_features.load()[0] if early else load_panel()[0]
    if not early:
        warmup.apply(p)
    days = exact_states(p, x, days)
    del p
    masks = days.to_numpy(dtype=bool)
    require(
        not days.isna().any().any()
        and days.columns[0] == "多头"
        and masks.shape[1] == 18,
        "状态维度错误",
    )
    positions = [nominal.reference(early, i) for i in (1, 2, 3)]
    return x, days.columns.tolist(), masks, positions, opening, mark


def shadow(source, rule):
    dates, _, states, positions, opening, mark = source
    mask = (
        np.ones(len(states), bool)
        if rule is None
        else states[:, int(rule[0])] == bool(rule[1])
    )
    base = np.arange(positions[0][0].shape[0], dtype=np.int32)
    route = np.where(mask, base[:, None], np.int32(-1))
    return [
        bank.exposures(route, p, s, opening, mark, 0, len(dates)) for p, s in positions
    ]


def raw(bundle, pts, prefix):
    out = np.empty((len(WINDOWS), len(pts), 3, len(bundle[0][0]), 2), np.float64)
    for j, t in enumerate(pts):
        stop = int(prefix + (t + 1 if t else 0))
        for i, width in enumerate(WINDOWS):
            start = max(0, stop - width)
            for k, obs in enumerate(bundle):
                z = bank.observe(*obs, start, stop)
                out[i, j, k, :, 0] = utility.frame(pd.DataFrame(z, columns=bank.DAILY))[
                    :, 0
                ]
                out[i, j, k, :, 1] = z[:, 0]
    return out


def comparison(raw_scores, basis):
    v = raw_scores[:, :, :, 0]
    grade = v.min(axis=1) if basis == "最低" else v.mean(axis=1)
    grade[(v <= -1.0e7).any(axis=1)] = -1.0e8
    return grade, raw_scores[:, :, :, 1].min(axis=1)


def adjust(base, sub, n, penalty):
    weight = n / np.maximum(n + penalty, 1.0)
    weight[(sub <= -1.0e7) | (base <= -1.0e7)] = 0.0
    return base + weight * (sub - base)


def regular(scores, templates):
    z = pd.DataFrame(scores.T)
    center = (
        z.where(z > -1.0e7)
        .groupby(templates, sort=False)
        .transform("median")
        .to_numpy()
        .T
    )
    return np.where(scores > -1.0e7, (scores + center) * 0.5, -1.0e8)


def top(g, typ, bonus, pts, end):
    ranks = ct.choose(g[:, None, :], typ, 0, -1.0e6, bonus, False)
    result = np.full((2, end), -1, np.int16)
    result[:, pts[0] :] = np.repeat(ranks, np.diff(np.r_[pts, end]), axis=1)
    return result


def branches(group, first, last, sign, lagged):
    return np.stack(
        [
            np.where(sign, first, last),
            np.where(sign, first, group),
            np.where(sign, group, last),
            np.where(lagged, first, last),
            np.where(sign, first, -1),
            np.where(sign, -1, last),
        ]
    )


def order(raw_full, positive, negative, templates, shape, pts, length, now, previous):
    strategy = []
    anchors = []
    for (i, _), basis in product(enumerate(WINDOWS), BASIS):
        baseline = comparison(raw_full[i], basis)[0]
        rising, n = comparison(positive[i], basis)
        falling, m = comparison(negative[i], basis)
        unconditional = regular(baseline, templates)
        for penalty in SOFT:
            above = regular(adjust(baseline, rising, n, penalty), templates)
            below = regular(adjust(baseline, falling, m, penalty), templates)
            for bonus in MARGIN:
                ranks = top(unconditional, shape, bonus, pts, length)
                a = top(above, shape, bonus, pts, length)
                b = top(below, shape, bonus, pts, length)
                strategy.append(branches(ranks, a, b, now, previous))
                anchors.append(ranks)
    return np.concatenate(strategy), np.array(anchors)


def groups(names):
    states = pd.DataFrame(
        product(names, WINDOWS, BASIS, SOFT, MARGIN, OPTIONS),
        columns=["state", "window", "basis", "penalty", "margin", "choice"],
    )
    controls = states[
        (states.state == names[0])
        & (states.penalty == SOFT[0])
        & (states.choice == OPTIONS[0])
    ].copy()
    controls["choice"] = "不分状态"
    controls["state"] = "不分状态"
    plans = (
        pd.concat([states, controls], ignore_index=True)
        .rename_axis("group")
        .reset_index()
    )
    pairs = plans.merge(pd.DataFrame(dict(gate=GATES)), how="cross")
    layout = (
        pairs.merge(pd.DataFrame(dict(first=FRACTIONS)), how="cross")
        .rename_axis("id")
        .reset_index()
    )
    primary = layout[
        (layout.window == 480)
        & (layout.basis == "均值")
        & (layout.penalty == 20)
        & (layout.margin == 0.25)
        & (layout.gate == 4)
        & (layout["first"] == 0.5)
    ].copy()
    return plans, pairs, layout, primary


def schedule(view, past, book, verify):
    tic = perf_counter()
    days, names, states = view[:3]
    prefix = len(past[0]) if past else 0
    n = len(days)
    pts = ct.slices(days, "每月", prefix)
    templates = book.template.to_numpy()
    shape = pd.factorize(book.setup)[0]
    current = shadow(view, None)
    previous = shadow(past, None) if past else None
    for idx, series in enumerate(current, start=1):
        ref = pb.observations(past is None, idx)
        require(
            all(np.array_equal(x, y) for x, y in zip(series, ref, strict=True)),
            "未分时段观察不一致",
        )
    whole = smooth.stitching(previous, current)
    active = smooth.flags(whole, prefix)
    raw_full = raw(whole, pts, prefix)
    ranks = []
    controls = None
    cuts = []
    for k, name in enumerate(names):
        observed = []
        values = []
        for sign in (True, False):
            bundle = smooth.stitching(
                shadow(past, (k, sign)) if past else None, shadow(view, (k, sign))
            )
            observed.append(bundle)
            values.append(raw(bundle, pts, prefix))
        today = states[:, k]
        yesterday = np.r_[past[2][-1, k] if past else False, today[:-1]]
        current, anchors = order(
            raw_full, *values, templates, shape, pts, n, today, yesterday
        )
        if k == 0:
            controls = anchors.reshape(-1, len(SOFT), len(MARGIN), 2, n)[:, 0].reshape(
                -1, 2, n
            )
        ranks.append(current)
        if verify:
            for cut in (int(pts[(13 * k + 9) % len(pts)]), n - 19):
                end = cut + 1
                stop = prefix + end
                sub = pts[pts < end]
                truncated = []
                for j in range(2):
                    part = [
                        tuple(x[:, :stop] for x in series) for series in observed[j]
                    ]
                    truncated.append(raw(part, sub, prefix))
                cropped = order(
                    raw_full[:, : len(sub)],
                    *truncated,
                    templates,
                    shape,
                    sub,
                    end,
                    today[:end],
                    yesterday[:end],
                )[0]
                require(np.array_equal(current[:, :, :end], cropped), "删未来改变名单")
                cuts.append(dict(state=name, cut=days[cut]))
        print(name, int(today.sum()), round(perf_counter() - tic, 2), flush=True)
    return np.concatenate([*ranks, controls]), active, cuts


def check_accounts(b, view):
    expected = exact_states(b.a.p, b.dates, b.states).to_numpy(bool)
    require(
        np.array_equal(b.dates, view[0]) and np.array_equal(expected, view[2]),
        "状态与日历复核不符",
    )
    for k in range(expected.shape[1]):
        for positive in (True, False):
            rule = (k * 94 + int(positive) * 17 + 24) % len(b.book)
            route = np.where(expected[:, k] == positive, rule, -1).astype(np.int32)
            simulated = bank.evaluate(b, route[None])
            manual, tickets = b.recheck(route)
            require(
                np.array_equal(simulated[1][0], manual.sells.cumsum())
                and np.allclose(
                    simulated[0][0], manual.nav, atol=1.0e-10, rtol=1.0e-10
                ),
                "独立状态账户不一致",
            )
            if len(tickets):
                indices = tickets.t.to_numpy() - b.a.begin
                require((expected[indices, k] == positive).all(), "越状态开仓")


def run(early):
    tic = perf_counter()
    view = historical(early)
    days, names = view[:2]
    dest = DIR / ("past" if early else "recent")
    _, pairs, layout, main = groups(names)
    control = main.index[-1]
    primary = main[
        (main.state == names[0]) | (main.state == "不分状态") | (main.choice == "双边")
    ].index
    table(dest / "layout.csv", layout)
    with pb.assets(early) as b:
        check_accounts(b, view)
        previous = None if early else historical(True)
        book, enabled, cuts = schedule(view, previous, b.book, True)
        root = ct.DIR / ("past" if early else "recent")
        with np.load(root / "schedule.npz") as reference:
            require(
                np.array_equal(reference["order"][10], book[main.loc[control, "group"]])
                and np.array_equal(reference["enabled"], enabled),
                "不分状态时未复现 C105",
            )
        np.savez_compressed(
            dest / "schedule.npz",
            order=book,
            enabled=enabled,
            days=days,
            states=view[2],
        )
        table(dest / "cuts.csv", pd.DataFrame(cuts))
        keys = pairs[["group", "gate"]].to_numpy(np.int32)
        years = range(2018, 2022) if early else range(2022, 2027)
        topics = basket.contexts(b)
        summaries = []
        daily = []
        trades = []
        for year in years:
            start = max(0, b.stamp(str(year) + "0101") - 1)
            raw_scores = ct.grid(
                keys,
                book,
                enabled,
                b.picks,
                b.sold,
                b.opening,
                b.mark,
                start,
                b.size[1],
                np.asarray(FRACTIONS),
            ).reshape(-1, 4)
            stats = pd.DataFrame(raw_scores, columns=bank.DAILY)
            stats[["n", "w"]] = stats[["n", "w"]].astype(int)
            stats["win"] = stats.w / stats.n.replace(0, np.nan)
            perf = utility.annotate(pd.concat([layout, stats], axis=1)).assign(
                begin=year
            )
            summaries.append(perf)
            ids = np.unique(
                np.r_[
                    primary,
                    perf.nlargest(4, "combined").index,
                    np.random.default_rng(year + 607).integers(len(perf), size=5),
                ]
            )
            for key in ids:
                h, o = ct.verify(
                    b, book, enabled, topics, perf.loc[key], start, b.size[1]
                )
                daily.append(h.assign(id=key, begin=year))
                if len(o):
                    trades.append(o.assign(id=key, begin=year))
            print(
                year,
                raw_scores[[0, control]].round(5).tolist(),
                round(perf_counter() - tic, 2),
                flush=True,
            )
        table(dest / "scores.parquet", pd.concat(summaries, ignore_index=True))
        table(dest / "daily.parquet", pd.concat(daily, ignore_index=True))
        table(dest / "orders.parquet", pd.concat(trades, ignore_index=True))
        dump(
            dest / "audit.json",
            dict(
                primary=[int(k) for k in primary],
                control=int(control),
                dates=len(cuts),
                checks=len(daily),
                strategies=len(layout),
                files={
                    k: digest(dest / k)
                    for k in (
                        "scores.parquet",
                        "daily.parquet",
                        "orders.parquet",
                        "cuts.csv",
                        "layout.csv",
                        "schedule.npz",
                    )
                },
            ),
        )
        print(
            "complete",
            len(layout),
            len(daily),
            len(cuts),
            round(perf_counter() - tic, 2),
            flush=True,
        )


def main():
    init()
    parser = argparse.ArgumentParser()
    parser.add_argument("--early", action="store_true")
    opt = parser.parse_args()
    run(opt.early)


if __name__ == "__main__":
    main()

"""前期预热与滚动收缩。学习只读取截点前的模拟盯市和已平仓指标。"""

from itertools import product
import argparse
from time import perf_counter
import gc

import numpy as np
import pandas as pd

from . import (
    allocations,
    bank,
    basket,
    consensus as cs,
    guarded,
    period_bank as pb,
    rank_slots as slots,
    roster,
    truncate,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "smooth"
LOCKED = False
WINDOWS = (480, -1, 0, 120, 240, 360, 420, 450, 465, 495, 510, 540, 600, 720, 960)
SHRINK = (0.5, 0, 0.25, 0.375, 0.625, 0.75, 0.875)
BASES = ("最弱", "等权", "确认期限")
CYCLES = ("每月", "每季", "半年", "每年")
GATES = (1, 4, 0, 2, 3, 5, 6, 7, 9, 10, 11, 12)
DESIGNS = (0, 1, 4, 10, 14, 24)
PRIMARY = ((480, "最弱", 1), (480, "等权", 4), (-1, "等权", 0))


def directory(early):
    return DIR / ("past" if early else "recent")


def stitching(past, current):
    if not past:
        return current
    result = []
    for previous, latest in zip(past, current, strict=True):
        nav = previous[0][:, -1:]
        require((nav > 0).all(), "早期观察账户出现清零，须重新定义预热")
        result.append(
            tuple(
                np.ascontiguousarray(
                    np.hstack([x, y * x[:, -1:] if k == 0 else y + x[:, -1:]])
                )
                for k, (x, y) in enumerate(zip(previous, latest))
            )
        )
    return result


def groups():
    return (
        pd.DataFrame(
            list(product(CYCLES, WINDOWS, BASES, SHRINK)),
            columns=["cycle", "window", "basis", "shrink"],
        )
        .rename_axis("group")
        .reset_index()
    )


def layout():
    p = groups().merge(pd.DataFrame({"gate": GATES}), how="cross")
    cfg = slots.designs().iloc[list(DESIGNS)].rename_axis("design").reset_index()
    settings = p.merge(cfg, how="cross").rename_axis("id").reset_index()
    chosen = []
    for window, basis, gate in PRIMARY:
        y = settings.loc[
            (settings.cycle == "每月")
            & (settings.window == window)
            & (settings.basis == basis)
            & (settings.shrink == 0.5)
            & (settings.gate == gate)
            & (settings.design == 0)
        ]
        require(len(y) == 1, "主方案不唯一")
        chosen.append(int(y.id.iat[0]))
    return p, cfg, settings, chosen


def view(bundle, end, width):
    start = max(0, end - width) if width else 0
    return np.stack(
        [
            utility.frame(
                pd.DataFrame(bank.observe(*q, start, end), columns=bank.DAILY)
            )[:, 0]
            for q in bundle
        ]
    )


def scores(s):
    # 映射后第一维分别为三种口径的最弱值、均值、明确期限版本。
    a = np.stack([s.min(axis=0), s.mean(axis=0), s[1]])
    a[:2, (s <= -1e7).any(axis=0)] = -1e8
    return a


def regularize(v, template):
    g = np.full_like(v, -1e8)
    for k in np.unique(template):
        group = template == k
        for i in range(len(v)):
            members = group & (v[i] > -1e7)
            if members.any():
                g[i, members] = np.median(v[i, members])
    f = np.asarray(SHRINK)[None, :, None]
    return ((1 - f) * v[:, None] + f * g[:, None]).reshape(-1, v.shape[1])


def picks(v, types):
    ix = np.argsort(-v, axis=1, kind="stable")
    leaders = np.full((len(v), 5), -1, np.int16)
    for i in range(len(v)):
        chosen = set()
        for j in ix[i]:
            if v[i, j] <= -1e7 or len(chosen) == 5:
                break
            if types[j] in chosen:
                continue
            leaders[i, len(chosen)] = j
            chosen.add(types[j])
    return leaders


def matrix(bundle, spec, days, prefix, stop=None):
    stop = stop or len(days)
    template = spec.template.to_numpy()
    types = pd.factorize(spec.setup)[0]
    orders = np.full(
        (len(CYCLES), len(WINDOWS), len(BASES) * len(SHRINK), 5, stop), -1, np.int16
    )
    cycles = [
        np.r_[0, cs.calendar(days, c, warmed=not LOCKED)]
        if prefix
        else cs.calendar(days, c)
        for c in CYCLES
    ]
    # 第一次用上一段最后一次收盘。其余月末用最近观察账户当日收盘后的记录。
    for t in cycles[0]:
        if t >= stop:
            break
        end = prefix if t == 0 else int(prefix + t + 1)
        data = {}
        for span in WINDOWS:
            if span < 0:
                continue
            active = min(span, end) if span else end
            if active not in data:
                data[active] = view(bundle, end, active)
        mixed = np.stack([data[min(w, end)] for w in (240, 480, 720)])
        combo = mixed.mean(axis=0)
        combo[(mixed <= -1e7).any(axis=0)] = -1e8
        current = []
        for span in WINDOWS:
            raw = combo if span == -1 else data[min(span, end) if span else end]
            current.append(picks(regularize(scores(raw), template), types))
        chosen = np.stack(current)
        for j, points in enumerate(cycles):
            if t in points:
                orders[j, :, :, :, t:] = chosen[:, :, :, None]
    return orders.reshape(-1, 5, stop)


def flags(bundle, prefix):
    return np.ascontiguousarray(roster.gates(bundle[1])[:, :, prefix:])


def members(selected, settings, orders, days, prefix):
    traces = []
    for i in selected:
        row = settings.loc[i]
        points = cs.calendar(days, row.cycle, warmed=bool(prefix and not LOCKED))
        if prefix:
            points = np.r_[0, points]
        prev = ""
        for t in points:
            top = orders[row.group, :, t]
            active = " ".join(map(str, top[: row.width]))
            traces.append(
                dict(
                    id=i,
                    signal=days[t],
                    through=days[t] if t else "20211231",
                    first=int(top[0]),
                    second=int(top[1]),
                    leaders=active,
                    changed=active != prev,
                )
            )
            prev = active
    return pd.DataFrame(traces)


def results(b, order, active, early, save):
    tic = perf_counter()
    pairs, variants, settings, ids = layout()
    table(save / "layout.csv", settings)
    qp = pairs[["group", "gate"]].to_numpy(np.int32)
    designs = variants[["seats", "width", "kind", "themes"]].to_numpy(np.int32)
    topics = basket.contexts(b)
    events = []
    paths = []
    reports = []
    checked = []
    start_years = (2018, 2019, 2020, 2021) if early else range(2022, 2027)
    for year in start_years:
        start = max(0, b.stamp(str(year) + "0101") - 1)
        score = slots.batch(
            qp,
            designs,
            order,
            active,
            b.picks,
            b.sold,
            topics,
            b.opening,
            b.mark,
            start,
            b.size[1],
        ).reshape((-1, 4))
        frame = pd.DataFrame(score, columns=bank.DAILY)
        frame[["n", "w"]] = frame[["n", "w"]].astype(int)
        z = utility.annotate(pd.concat([settings, frame], axis=1))
        z["win"] = z.w / z.n.replace(0, np.nan)
        z["begin"] = year
        reports.append(z)
        tests = np.unique(
            [
                *ids,
                *z.combined.nlargest(2).index,
                *np.random.default_rng(year + 807).integers(0, len(z), 5),
            ]
        )
        for i in tests:
            h, o = cs.actual(b, order, active, topics, z.loc[i], start, b.size[1])
            s = dict(begin=year, id=int(i))
            paths.append(h.assign(**s))
            if not o.empty:
                events.append(o.assign(**s))
            checked.append(dict(**s, bids=len(o)))
        print(
            year,
            len(z),
            score[ids].round(4).tolist(),
            round(perf_counter() - tic, 2),
            flush=True,
        )
    table(save / "scores.parquet", pd.concat(reports, ignore_index=True))
    table(save / "daily.parquet", pd.concat(paths, ignore_index=True))
    table(save / "orders.parquet", pd.concat(events, ignore_index=True))
    table(save / "checked.csv", pd.DataFrame(checked))
    return ids, settings


def convergence(orders, enabled, days, settings, ids):
    old = (
        guarded.DIR / ("templates_locked" if LOCKED else "templates") / "schedules.npz"
    )
    with np.load(old) as src:
        require(np.array_equal(src["days"], days), "日历不符")
        idx = next(t for t in cs.calendar(days, "每月") if t + 1 >= 480)
        for ident, group in zip(ids[:2], (597, 589)):
            row = settings.loc[ident]
            require(
                np.array_equal(
                    orders[row.group, :, idx:], src["order"][group, :, idx:]
                ),
                "预热滚动排名未收敛",
            )
        d = enabled[4] != src["enabled"][4]
        return dict(
            same_date=str(days[idx]),
            early_state_diff=int(d.sum()),
            last_diff=str(days[np.where(d)[1].max()]) if d.any() else "",
        )


def run(early, verify):
    folder = directory(early)
    folder.mkdir(exist_ok=True, parents=True)
    before = None if early else [pb.observations(True, h) for h in (1, 2, 3)]
    now = [pb.observations(early, h) for h in (1, 2, 3)]
    bundle = stitching(before, now)
    prefix = bundle[0][0].shape[1] - now[0][0].shape[1]
    tic = perf_counter()
    with pb.assets(early) as b:
        days = b.dates
        book = b.book
        orders = matrix(bundle, book, days, prefix)
        active = flags(bundle, prefix)
        print("plan", early, orders.shape, round(perf_counter() - tic, 2), flush=True)
        np.savez_compressed(
            folder / "schedule.npz", order=orders, enabled=active, days=days
        )
        ids, settings = results(b, orders, active, early, folder)
        table(folder / "members.csv", members(ids, settings, orders, days, prefix))
        closed = [] if early else convergence(orders, active, days, settings, ids)
        cuts = []
        if verify:
            for t in np.r_[cs.calendar(days, "每年"), len(days) - 17]:
                end = int(t) + 1
                short = [tuple(x[:, :end] for x in item) for item in now]
                short[1] = allocations.series(truncate.truncate(b, end))
                part = stitching(before, short)
                require(
                    np.array_equal(
                        matrix(part, book, days, prefix, end), orders[:, :, :end]
                    ),
                    "删掉未来改变名单",
                )
                require(
                    np.array_equal(flags(part, prefix), active[:, :, :end]),
                    "删掉未来改变暂停状态",
                )
                cuts.append(str(days[t]))
        dump(
            folder / "audit.json",
            dict(
                primary=ids,
                designs=len(settings),
                cuts=cuts,
                convergence=closed,
                files={
                    f.name: digest(f)
                    for f in folder.iterdir()
                    if f.suffix in (".csv", ".npz", ".parquet")
                },
            ),
        )
        print(folder, ids, closed, cuts, round(perf_counter() - tic, 2), flush=True)


def main():
    global DIR, LOCKED
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--period", choices=("past", "recent", "both"), default="both")
    cli.add_argument("--quick", action="store_true")
    cli.add_argument("--first-year-locked", action="store_true")
    opt = cli.parse_args()
    LOCKED = opt.first_year_locked
    DIR = guarded.DIR / ("smooth_locked" if LOCKED else "smooth")
    for early in [False, True]:
        if opt.period == ("recent" if early else "past"):
            continue
        run(early, not opt.quick)
        gc.collect()


if __name__ == "__main__":
    main()

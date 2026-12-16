"""独立观察多个邻近窗口。按各月末可见的投票切换下一笔，不改动持仓。"""

import argparse
from functools import lru_cache
from itertools import product
from time import perf_counter
import warnings

import numpy as np
import pandas as pd

from . import (
    bank,
    lookback_grid as lk,
    market_grid as mg,
    nested,
    rank_train as tr,
    relearn as rl,
    single_rank as sr,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "pool"
STATS = ["share", "first_good", "second_good"]
MARGINS = (0.0, 0.025, 0.05, 0.1, 0.15)
PERIODS = (1, 2, 3, 6)
BASIC = ("median", 0.05, 2, "immediate")
EPS = 1e-12


def source(k):
    if k == "original":
        return [rl.DIR / "control"]
    stem, radius = k.split("_")
    radius = int(radius)
    if stem == "market":
        info = pd.read_csv(nested.read(mg.DIR, "definition.csv"))
        info = info[
            info.study.eq("grid")
            & (info.hot.sub(50).abs() <= radius)
            & (info.limit.sub(80).abs() <= radius)
        ]
        # 每个定义投独立的一票，无论是否在此批数据上恰好相同。
        return [mg.DIR / x / "paths" for x in info.key]
    span = range(max(5, 10 - radius), min(20, 10 + radius) + 1)
    pairs = list(product(span, repeat=2))
    if stem == "diagonal":
        pairs = [(i, i) for i in span]
    elif stem == "a":
        pairs = [(i, 10) for i in span]
    elif stem == "b":
        pairs = [(10, i) for i in span]
    elif stem == "plus":
        pairs = [(a, b) for a, b in pairs if a == 10 or b == 10]
    else:
        require(stem == "square", "没有此表决方案")
    return [lk.DIR / f"{a}_{b}" / "paths" for a, b in pairs]


@lru_cache(maxsize=512)
def read(folder):
    f = nested.read(folder, "polls.csv")
    obs = pd.read_csv(f, dtype={"update": str, "through": str, "start": str})
    require(
        obs["update"].is_monotonic_increasing
        and obs["update"].is_unique
        and obs.through.dropna().is_unique
        and (obs.through.fillna("") <= obs["update"]).all()
        and (obs[STATS].isna().all(axis=1) | obs[STATS].notna().all(axis=1)).all()
        and (obs[STATS].fillna(0).ge(0) & obs[STATS].fillna(0).le(1)).all().all(),
        "投票日期或范围异常",
    )
    return obs


def pack(folders):
    base = read(rl.DIR / "control")
    cube = []
    for folder in folders:
        q = read(folder)
        require(
            q[["update", "through", "start"]].equals(
                base[["update", "through", "start"]]
            ),
            "观察起止日不同",
        )
        cube.append(q[STATS].to_numpy(float))
    require(len(cube) > 0, "无票")
    return np.stack(cube)


def aggregate(cube, kind):
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "ignore",
            category=RuntimeWarning,
            message="(All-NaN slice encountered|Mean of empty slice)",
        )
        if kind == "median":
            return np.nanmedian(cube, axis=0)
        if kind == "mean":
            return np.nanmean(cube, axis=0)
        require(kind == "vote", "未知汇总方法")
        cut = np.array([0.5, 0.25, 0.25])
        return np.nanmean(
            np.where(np.isnan(cube), np.nan, (cube > cut + EPS).astype(float)), axis=0
        )


def confirm(values, bound, margin, count, *, hold=False):
    require(count >= 1 and margin >= 0, "错误缓冲")
    signal = np.zeros(len(values), bool)
    state = False
    votes = 0
    for i, v in enumerate(values):
        if not np.isfinite(v):
            if not hold:
                state = False
            votes = 0
        else:
            opposite = v < bound - margin - EPS if state else v > bound + margin + EPS
            if margin == 0 and state and not hold:
                opposite = v <= bound + EPS
            votes = votes + 1 if opposite else 0
            if votes >= count:
                state = not state
                votes = 0
        signal[i] = state
    return signal


def decide(data, kind, margin, count, style):
    # 当月证据中的高低档建立在已选定的同一名次上。
    second = confirm(data[:, 0], 0.50, margin, count, hold=True)
    strength = np.where(second, data[:, 2], data[:, 1])
    point = 0.5 if kind == "vote" else 0.25
    if style == "immediate":
        full = strength > point + EPS
    elif style == "confirm":
        full = confirm(strength, point, 0, count)
    else:
        require(style == "band", "未知仓位确认")
        full = confirm(strength, point, margin, count)
    return second, full


def policies():
    yield BASIC
    for args in product(
        ("median", "mean", "vote"), MARGINS, PERIODS, ("immediate", "confirm", "band")
    ):
        if args != BASIC:
            yield args


def catalogue(groups):
    base = read(rl.DIR / "control")
    votes = []
    dep = []
    labels = []
    sequence = []

    def register(group, family, margin, count, style, pair):
        labels.append(
            dict(
                id=len(labels),
                group=group,
                family=family,
                margin=margin,
                count=count,
                style=style,
            )
        )
        sequence.append(np.stack(pair))

    register(
        "control",
        "unchanged",
        0.0,
        1,
        "base",
        (base.second.to_numpy(), base.full.to_numpy()),
    )
    for group in groups:
        items = source(group)
        cube = pack(items)
        for j, folder in enumerate(items):
            dep.append(
                dict(
                    group=group,
                    number=j,
                    path=folder.relative_to(rl.DIR).as_posix(),
                    sha=digest(folder / "polls.csv"),
                )
            )
        values = {}
        for family in ("median", "mean", "vote"):
            data = aggregate(cube, family)
            values[family] = data
            votes.append(
                pd.DataFrame(data, columns=STATS).assign(
                    group=group,
                    family=family,
                    update=base["update"],
                    through=base.through,
                    available=np.isfinite(cube[:, :, 0]).sum(axis=0),
                    total=len(items),
                )
            )
        for args in policies():
            register(group, *args, decide(values[args[0]], *args))
    keys, rev = np.unique(np.stack(sequence), axis=0, return_inverse=True)
    settings = pd.DataFrame(labels).assign(path=rev.reshape(-1))
    return settings, keys, pd.concat(votes, ignore_index=True), pd.DataFrame(dep)


def paths(src, order, flags, early):
    policy = rl.policies()
    first = max(0, int(src.days.searchsorted("20180101")) - 1) if early else 0
    output = []
    for high in (False, True):
        for second in (False, True):
            ballot = pd.DataFrame(
                {"update": [src.days[first]], "full": [high], "second": [second]}
            )
            choices, _ = rl.choose(
                policy,
                order[:, :, first:],
                flags[:, :, first:],
                src.days[first:],
                ballot,
            )
            output.append(np.pad(choices, ((0, 0), (first, 0)), constant_values=-1))
    return np.stack(output)


def prepare(early):
    src = rl.raw(early)
    q, order, flags, dates = sr.schedules(early)
    require(
        q[~q.keep_slot].reset_index(drop=True).equals(rl.policies())
        and np.array_equal(dates, src.days),
        "可用观察方法改变",
    )
    return src, paths(src, order, flags, early)


def apply(tensor, keys, days):
    dates = read(rl.DIR / "control")["update"].to_numpy()
    active = dates.searchsorted(days, "right") - 1
    valid = active >= 0
    active = np.maximum(0, active)
    second = keys[:, 0, active] & valid
    full = keys[:, 1, active] & valid
    choice = (2 * full + second).astype(np.intp)
    routes = tensor.transpose(0, 2, 1)[choice, np.arange(tensor.shape[2])].transpose(
        0, 2, 1
    )
    return np.ascontiguousarray(routes.reshape(-1, len(days))), np.repeat(
        full, tensor.shape[1], axis=0
    )


def score(src, tensor, keys, early, *, starts=None, profiles=rl.PROFILES):
    years = (
        (range(2018, 2022) if early else range(2022, 2027))
        if starts is None
        else starts
    )
    output = []
    for k in range(0, len(keys), 128):
        seg = keys[k : k + 128]
        route, high = apply(tensor, seg, src.days)
        ids = np.repeat(k + np.arange(len(seg)), len(profiles))
        labels = np.tile(profiles, len(seg))
        for year in years:
            first = max(0, int(src.days.searchsorted(str(year) + "0101")) - 1)
            nav = tr.simulate(route, high, *src.prices, first, len(src.days))
            output.append(bank.summarize(nav).assign(path=ids, algo=labels, begin=year))
    return pd.concat(output, ignore_index=True)


def verify(data, control):
    old = pd.read_csv(nested.read(rl.DIR / "control", "scores.csv"))
    both = old.merge(
        data[data.path.eq(control)], on=["algo", "begin"], validate="one_to_one"
    )
    require(
        len(both) == len(rl.PROFILES) * 9
        and all(
            np.allclose(
                both[k + "_x"], both[k + "_y"], rtol=1e-11, atol=1e-11, equal_nan=True
            )
            for k in bank.DAILY
        ),
        "原策略未复现",
    )


def run(dest, groups):
    tic = perf_counter()
    q, keys, stats, dep = catalogue(groups)
    print(len(q), len(keys), len(dep), flush=True)
    root = DIR / dest
    table(root / "policies.csv", q)
    table(root / "stats.parquet", stats)
    table(root / "inputs.csv", dep)
    np.savez_compressed(
        root / "switches.npz",
        keys=keys,
        updates=read(rl.DIR / "control")["update"].to_numpy(str),
    )
    data = []
    for early in (True, False):
        src, tensor = prepare(early)
        data.append(score(src, tensor, keys, early))
        print(early, round(perf_counter() - tic, 1), flush=True)
        del src, tensor
    results = pd.concat(data, ignore_index=True)
    verify(results, q.path.iloc[0])
    table(root / "scores.parquet", results)
    primary = q[
        q.family.eq(BASIC[0])
        & q.margin.eq(BASIC[1])
        & q["count"].eq(BASIC[2])
        & q["style"].eq(BASIC[3])
        | (q.id == 0)
    ].merge(results, on="path")
    table(root / "primary.csv", primary)
    dump(
        root / "audit.json",
        dict(
            files={
                k: digest(root / k)
                for k in (
                    "policies.csv",
                    "stats.parquet",
                    "inputs.csv",
                    "switches.npz",
                    "scores.parquet",
                    "primary.csv",
                )
            },
            algorithms=len(q),
            states=len(keys),
            runs=len(q) * 171,
            actual=len(results),
            source=digest(__file__),
        ),
    )
    print(
        primary[primary.algo.eq("b_r1104") & primary.begin.eq(2022)][
            ["group", "n", "w", "equity", "dd", "combined"]
        ].to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("dest")
    cli.add_argument("groups", nargs="+")
    args = cli.parse_args()
    init()
    run(args.dest, args.groups)


if __name__ == "__main__":
    main()

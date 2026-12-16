"""单日大盘条件经历史排序影响月末投票的传导过程。直接截断历史，用当天之前的交易回放。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd

from . import (
    bank,
    catalog_speed as fast,
    market_split as ms,
    nested,
    rank_records as rec,
    relearn as rl,
    single_rank as sr,
)
from .common import init, dump, digest, table
from ..settings import require

DIR = ms.DIR / "trace"


def record(position, order, flags, keys, lo, hi):
    n = len(keys)
    stats = np.empty((2, n, 4))
    routes = np.empty((2, n, hi), np.int16)
    for side in [0, 1]:
        for step in range(0, n, 2048):
            stop = min(n, step + 2048)
            plan = sr.prepare(keys[step:stop], order, flags, side)
            routes[side, step:stop] = plan[:, :hi]
            state = bank.exposures(plan, *position.prices, 0, hi)
            require((state[0] > 0).all(), "票决观察账户有零净值")
            stats[side, step:stop] = bank.observe(*state, lo, hi)
    return stats, routes


def reconstruct(src, early, policy, poll, until):
    ticks = src.days
    j = int(np.searchsorted(ticks, until, side="right"))
    require(j >= 480 and ticks[j - 1] == until, "本段观察期不足")
    lo = j - 480
    need = policy[["group", "gate"]].to_numpy(np.int32)
    with fast.faster():
        order, flags = rl.schedule(src, early)
    require(
        (flags.shape[2] == len(ticks)) and np.array_equal(src.days, ticks),
        "证券日期变化",
    )
    stats, route = record(src, order, flags, need, lo, j)
    numbers = rl.precise(stats, policy.kind.to_numpy())
    row = poll[poll["update"] == until].iloc[0]
    for name, value in numbers.items():
        require(
            np.isclose(float(value), float(row[name]), rtol=1e-10, atol=1e-10),
            "月末原始票数不同 " + name,
        )
    grades = rec.scores(stats)
    support = (stats[:, :, 0] >= 4).all(axis=0)
    frame = policy.copy()
    frame["enough"] = support
    frame["first"] = grades[0]
    frame["other"] = grades[1]
    frame["used"] = np.where(support, (grades[1] > 0).astype(int), -1)
    for side, s in enumerate(("old", "new")):
        for i, k in enumerate(bank.DAILY):
            frame[s + "_" + k] = stats[side, :, i]
    return frame, route, order[:, :, :j], flags[:, :, :j], numbers, lo


def statdates(ticks, mutations):
    keep = np.any(mutations, axis=tuple(range(mutations.ndim - 1)))
    valid = np.flatnonzero(keep)
    return dict(
        first=ticks[valid[0]] if len(valid) else "",
        last=ticks[valid[-1]] if len(valid) else "",
        changes=int(mutations.sum()),
        days=int(keep.sum()),
    )


def run(day, until):
    tic = perf_counter()
    directory = DIR / day / until
    a, b, days, mask, eligible = ms.load()
    d = int(np.searchsorted(days.day, day))
    require(
        eligible[d] and day == days.day.iat[d] and day < until,
        "需选择已测试且位于观察日之前的日期",
    )
    alt = mask.copy()
    alt[d] = not alt[d]
    left, right = ms.split(a, b, alt)
    for base, revised in ((a[0], left), (b[0], right)):
        for i, (x, y) in enumerate(zip(base.prices, revised.prices, strict=True)):
            if i >= 2:
                require(np.array_equal(x, y, equal_nan=True), "大盘条件改动影响价格")
            else:
                require(
                    np.all(base.days[np.any(x != y, axis=0)] == day), "其他日候选变化"
                )
    policy = rl.policies()

    def polls(root):
        return pd.read_csv(nested.read(root, "polls.csv"), dtype={"update": str})

    summary = []
    for i, (old, current, folder) in enumerate(
        [(a[0], b[0], rl.DIR / "control"), (left, right, ms.DIR / "day" / day)]
    ):
        report = reconstruct(current, old, policy, polls(folder), until)
        summary.append(report)
        print(i, report[4], round(perf_counter() - tic, 2), flush=True)
    before, after = summary
    start = before[-1]
    ticks = right.days[: before[1].shape[-1]]
    diff = after[1] != before[1]
    timeline = []
    for name, j in [("名次", 2), ("胜率准入", 3), ("候选方法", 1)]:
        vary = after[j] != before[j]
        record = statdates(ticks, vary)
        require(not record["changes"] or record["first"] >= day, "未来开关影响过去")
        timeline.append(dict(stage=name, **record))
    for i, k in enumerate(["首位", "次位"]):
        timeline.append(
            dict(stage=k + "观察期内", **statdates(ticks[start:], diff[i, :, start:]))
        )
    groups = []
    for j, item in enumerate(summary):
        sheet = item[0]
        sheet["route_changed"] = diff[1].sum(1)
        sheet["changed_480"] = diff[1, :, start:].sum(1)
        sheet["changed_before"] = diff[1, :, :start].sum(1)
        sheet["variant"] = j
        groups.append(sheet)
    rows = pd.concat(groups, ignore_index=True)
    result = before[0][
        ["plan", "kind", "used", "changed_before", "changed_480"]
    ].assign(after=after[0].used)
    changed = result.used != result.after
    if day < b[0].days[0]:
        require((diff[:, changed, :].sum(axis=(0, 2)) > 0).all(), "投票变化无持仓来源")
    else:
        t = np.searchsorted(ticks, day)
        same = changed.to_numpy() & ~diff.any(axis=(0, 2))
        chosen = before[1][:, same, t]
        signal_change = right.prices[0][:, t] != b[0].prices[0][:, t]
        require(
            ((chosen >= 0) & signal_change[chosen]).any(0).all(),
            "观察账户变化须来自当日候选差异或后续名次变化",
        )

    def sides(sheet):
        gap = sheet.other - sheet["first"]
        return np.where(
            ~sheet.enough, -1, np.where(gap > 1e-10, 2, np.where(gap < -1e-10, 0, 1))
        )

    result["vote_before"] = sides(before[0])
    result["vote_after"] = sides(after[0])
    result["modified"] = changed
    vote_change = result.vote_before != result.vote_after
    matrix2 = result.groupby(
        ["kind", "vote_before", "vote_after"], as_index=False
    ).size()
    matrix = result.groupby(["kind", "used", "after"], as_index=False).size()
    basis = pd.DataFrame([x[4] for x in summary]).assign(
        source=["原始", "当日单独翻转"]
    )
    table(directory / "transitions.csv", matrix)
    table(directory / "preference.csv", matrix2)
    table(directory / "polls.csv", basis)
    table(directory / "timeline.csv", pd.DataFrame(timeline))
    table(directory / "replay.parquet", rows)
    table(directory / "modified.csv", result[changed | vote_change])
    dump(
        directory / "audit.json",
        dict(
            day=day,
            until=until,
            start=ticks[start],
            pairs=len(policy),
            observations=len(rows) * 2,
            alterations=int(changed.sum()),
            preference=int(vote_change.sum()),
            code=digest(__file__),
            files={
                k: digest(directory / k)
                for k in [
                    "transitions.csv",
                    "polls.csv",
                    "timeline.csv",
                    "replay.parquet",
                    "modified.csv",
                    "preference.csv",
                ]
            },
        ),
    )
    print(pd.DataFrame(timeline).to_string(index=False))
    print(matrix.to_string(index=False))
    print(int(changed.sum()), ticks[start], round(perf_counter() - tic, 1))


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("day")
    cli.add_argument("until")
    args = cli.parse_args()
    init()
    run(args.day, args.until)


if __name__ == "__main__":
    main()

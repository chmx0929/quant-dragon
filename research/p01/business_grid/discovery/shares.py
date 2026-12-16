"""仓位比例、双空仓再分配与单笔集中度。只用现金，在相同成交日程下核算。"""

from itertools import product

import numpy as np
import pandas as pd

from ..settings import require
from . import guarded, roster_audit, utility
from .common import init, digest, dump, table

WEIGHTS = (0.25, 1 / 3, 0.4, 0.5, 0.6, 2 / 3, 0.75)
CYCLES = ("独立复投", "年", "季", "月", "双空即调")
SOURCE = "verified/2"
DIR = guarded.DIR / "shares"


def path_stats(nav, returns):
    raw = np.asarray(returns, dtype=float)
    n = int(np.isfinite(raw).sum())
    w = int((raw > 1e-12).sum())
    require((nav > 0).all() and abs(nav[0] - 1) < 1e-12, "净值应正且起点为一")
    dd = 1 - nav / np.maximum.accumulate(nav)
    bottom = int(dd.argmax())
    return dict(
        n=n,
        w=w,
        win=w / n if n else np.nan,
        equity=nav[-1],
        dd=dd[bottom],
        combined=utility.scores(nav[-1], n, w, dd[bottom])[0],
    )


def schedule(dates, orders, nslots):
    n = len(dates)
    occupied = np.zeros((n, nslots), bool)
    invest = np.zeros((n, nslots), bool)
    for x in orders.itertuples():
        i = int(x.slot)
        entry = dates.searchsorted(x.entry)
        exit_at = dates.searchsorted(x.exit) if x.exit else n
        require(
            0 < entry < exit_at <= n
            and dates[entry] == x.entry
            and dates[entry - 1] == x.signal
            and (not x.exit or dates[exit_at] == x.exit),
            "交易边界错位",
        )
        require(not invest[entry : min(n, exit_at + 1), i].any(), "同一子账户重合")
        occupied[entry:exit_at, i] = True
        invest[entry : exit_at + 1, i] = True
    return occupied, invest


def periods(dates, cycle):
    if cycle == "独立复投":
        return np.zeros(len(dates), int)
    if cycle == "双空即调":
        return np.arange(len(dates))
    month = np.array([int(x[:4]) * 12 + int(x[4:6]) - 1 for x in dates])
    return month // {"年": 12, "季": 3, "月": 1}[cycle]


def fractions(unit, flat, bucket, weight):
    """t 日收盘先结算当天盈亏，第一次双空时再对现有现金分配，次日生效。"""
    require(0 < weight < 1 and len(flat) == len(bucket) == len(unit), "仓位参数")
    target = np.array([weight, 1 - weight])
    allocation = np.empty_like(unit)
    allocation[0] = target
    previous = bucket[0]
    exchanges = 0
    for t in range(1, len(unit)):
        balances = allocation[t - 1] * (unit[t] / unit[t - 1])
        if flat[t] and bucket[t] != previous:
            balances = balances.sum() * target
            exchanges += 1
            previous = bucket[t]
        allocation[t] = balances
    return allocation, exchanges


def omit(unit, dates, tickets):
    change = np.ones_like(unit)
    change[1:] = unit[1:] / unit[:-1]
    for x in tickets.itertuples():
        stop = int(dates.searchsorted(x.exit)) + 1 if x.exit else len(dates)
        start = int(dates.searchsorted(x.entry))
        change[start:stop, int(x.slot)] = 1.0
    return np.cumprod(change, axis=0).mean(axis=1)


def measure(stamp, path, tickets):
    dates = path.day.to_numpy()
    unit = path.filter(regex=r"^slot_[01]$").to_numpy()
    h, i = schedule(dates, tickets, 2)
    changes = unit.copy()
    changes[0] = 0
    changes[1:] = unit[1:] / unit[:-1] - 1
    require(np.max(np.abs(changes[~i])) < 1e-12, "空仓生息")
    require(
        np.allclose(path.nav, unit.mean(axis=1), atol=1e-11, rtol=1e-11), "比例还原失败"
    )
    flat = ~h.any(axis=1)
    scenarios = []
    stats = []
    for j in (0, 1):
        side = tickets[tickets.slot.eq(j)]
        stats.append(
            dict(
                **stamp,
                rank=j + 1,
                open_now=bool(h[-1, j]),
                **path_stats(unit[:, j], side.net),
            )
        )
    for cycle, w in product(CYCLES, WEIGHTS):
        bucket = periods(dates, cycle)
        alloc, n = fractions(unit, flat, bucket, w)
        nav = alloc.sum(axis=1)
        if cycle == CYCLES[0]:
            require(
                np.allclose(nav, unit @ [w, 1 - w], rtol=1e-11, atol=1e-11),
                "子仓净值不一致",
            )
        scenarios.append(
            dict(
                **stamp,
                first=w,
                cycle=cycle,
                changes=n,
                end_share=alloc[-1, 0] / nav[-1],
                **path_stats(nav, tickets.net),
            )
        )
    # 去掉交易仅是收益归因，不改变当时的候选、席位占用或观察账户。
    omission = []
    subsets = [("全数", "", tickets.iloc[:0])]
    for kind in ("code", "concept", "expert", "relation", "entry_year"):
        for name, sub in tickets.groupby(kind):
            subsets.append((kind, str(name), sub))
    for k in (1, 3, 5, 10):
        subsets.append(
            ("前几笔最高收益", str(k), tickets[tickets.net.gt(0)].nlargest(k, "net"))
        )
    for kind, cut, sub in subsets:
        reduced = omit(unit, dates, sub)
        keep = tickets.drop(index=sub.index)
        out = path_stats(reduced, keep.net)
        if not len(sub):
            require(np.allclose(reduced, path.nav), "还原误差")
        omission.append(dict(**stamp, kind=kind, cut=cut, excluded=len(sub), **out))
    return scenarios, stats, omission


def main():
    init()
    root = roster_audit.outpath(SOURCE)
    frame = pd.read_parquet(root / "daily.parquet")
    raw = pd.read_parquet(root / "annotated.parquet")
    raw["entry_year"] = raw.entry.str[:4]
    out = [[], [], []]
    for algo, begin in product(("m0", "m25"), range(2023, 2027)):
        path = frame[(frame.algo == algo) & (frame.begin == begin)]
        tickets = raw[(raw.algo == algo) & (raw.begin == begin)]
        for dest, items in zip(
            out, measure(dict(algo=algo, begin=begin), path, tickets)
        ):
            dest.extend(items)
    names = ["proportions.csv", "sides.csv", "leave_out.csv"]
    for file, items in zip(names, out):
        table(DIR / file, pd.DataFrame(items))
    dump(
        DIR / "audit.json",
        dict(
            cases=list(map(len, out)),
            source=SOURCE,
            source_hashes={
                f: digest(root / f) for f in ("daily.parquet", "annotated.parquet")
            },
            hashes={f: digest(DIR / f) for f in names},
        ),
    )
    print(DIR, list(map(len, out)), flush=True)


if __name__ == "__main__":
    main()

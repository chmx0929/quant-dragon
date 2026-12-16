"""把收盘票数结果映射到实际可执行事件。仅对完全相等的日期和股票序列复用计算。"""

import argparse
from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit

from . import (
    bank,
    catalog_source as cs,
    nested,
    rank_changes as rc,
    rank_train as tr,
    relearn as rl,
    shape_votes as votes,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = votes.DIR / "cross"
GAPS = (0, 150, 300, 500, 1100)
BASE = (33, 2, 44)


@njit(cache=True)
def expand(orders, levels, market):
    out = np.empty((len(market), 5, len(orders)), np.int32)
    ends = np.zeros((len(market), 5), np.int32)
    for r in range(len(market)):
        for t in range(len(orders)):
            if orders[t] < 0 or not market[r, t]:
                continue
            for c in range(int(levels[t]), 5):
                out[r, c, ends[r, c]] = orders[t]
                ends[r, c] += 1
    return out, ends


def market_paths(orders, levels, market):
    mapping = np.empty((len(orders), len(market), len(GAPS)), np.int32)
    library = {}
    tic = perf_counter()
    for i in range(len(orders)):
        data, ends = expand(orders[i], levels[i], market)
        for k in range(len(market)):
            for c in range(len(GAPS)):
                key = data[k, c, : ends[k, c]].tobytes()
                mapping[i, k, c] = library.setdefault(key, len(library))
        if i % 500 == 0:
            print(i, len(library), round(perf_counter() - tic, 1), flush=True)
    start = np.empty(len(library) + 1, np.int64)
    start[0] = 0
    for i, key in enumerate(library):
        start[i + 1] = start[i] + len(key) // 4
    buffer = np.empty(start[-1], np.int32)
    for i, key in enumerate(library):
        buffer[start[i] : start[i + 1]] = np.frombuffer(key, np.int32)
    return mapping, start, buffer


def load(early, stage=2):
    region = rl.STAGES[0 if early else 1]
    folder = votes.DIR / str(stage) / region
    with np.load(nested.read(folder, "daily.npz")) as f:
        raw = f["picks"]
        days = f["days"]
        codes = f["codes"]
    archived = cs.DIR / region
    tape = cs.load(archived)
    require(
        np.array_equal(days, tape.days)
        and np.array_equal(codes, tape.codes)
        and (raw >= -1).all()
        and (raw < len(codes)).all(),
        "当晚名单与交易日不符",
    )
    t = np.arange(len(days))
    accepted = tape.status[stage - 1, t, raw]
    caps = tape.levels[stage - 1, t, raw]
    require(
        np.array_equal(accepted >= 0, caps < 5)
        and (raw[accepted >= 0] >= 0).all()
        and (caps >= 0).all(),
        "空计划变成成交",
    )
    events = np.unique(accepted[accepted >= 0])
    lookup = np.full(len(tape.sold) + 1, -1, np.int32)
    lookup[events] = np.arange(len(events), dtype=np.int32)
    orders = lookup[accepted]
    i, d = np.where(orders >= 0)
    stock = raw[i, d]
    code = np.full(len(events), -1, np.int32)
    when = code.copy()
    code[orders[i, d]] = stock
    when[orders[i, d]] = d
    require(
        np.array_equal(when[orders[i, d]], d)
        and np.array_equal(code[orders[i, d]], stock)
        and (np.diff(when) >= 0).all(),
        "事件日期或公司错位",
    )
    sales = tape.sold[events]
    require(
        (sales >= when[:, None] + 2).all() and (sales <= len(days)).all(),
        "退出时点越界",
    )
    return tape, raw, orders, caps, events, code, when, sales


def reference(src, tape, raw, orders, levels, sales, early, primary, dest):
    market, cap, sell = BASE
    p = np.where(tape.market[market], raw, -1)
    fill = (orders >= 0) & (levels <= cap) & tape.market[market]
    confirmed = np.where(fill, sales[orders, sell], -1)
    profiles = np.arange(len(raw))
    ids = np.broadcast_to(profiles[:, None], raw.shape)
    opening, mark = src.prices[-2:]
    frames = []
    rows = []
    curves = []
    for year in range(2017, 2022) if early else range(2022, 2027):
        start = max(0, int(src.days.searchsorted(f"{year}0101")) - 1)
        account = tr.simulate(
            ids,
            np.ones_like(ids, dtype=bool),
            p,
            confirmed,
            opening,
            mark,
            start,
            len(src.days),
        )
        scores = bank.summarize(account).assign(begin=year, id=profiles)
        frames.append(scores)
        outcomes = rc.recheck(
            ids[primary],
            np.ones(len(src.days), bool),
            (p, confirmed, opening, mark),
            start,
            src.days,
            src.codes,
            scores.loc[primary, bank.DAILY].to_numpy(float),
        )
        rows.extend(dict(**v, begin=year) for v in outcomes)
        curves.append(
            pd.DataFrame(
                dict(
                    begin=year,
                    day=src.days[start:],
                    nav=account[0][primary],
                    n=account[1][primary],
                    w=account[2][primary],
                )
            )
        )
    scores = pd.concat(frames, ignore_index=True)
    table(dest / "base.parquet", scores)
    table(dest / "orders.csv", pd.DataFrame(rows))
    table(dest / "daily.csv", pd.concat(curves, ignore_index=True))
    print(
        scores[scores.id.eq(primary)][["begin", "n", "w", "equity", "dd", "combined"]]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def run(early, stage):
    tic = perf_counter()
    region = rl.STAGES[0 if early else 1]
    dest = DIR / str(stage) / region
    src = rl.raw(early)
    tape, raw, orders, levels, events, codes, when, sales = load(early, stage)
    require(
        np.array_equal(src.days, tape.days) and np.array_equal(src.codes, tape.codes),
        "复算日历变化",
    )
    spec, primary = votes.spec()
    table(dest / "rules.csv", spec)
    print(region, raw.shape, len(events), round(perf_counter() - tic, 1), flush=True)
    reference(src, tape, raw, orders, levels, sales, early, primary, dest)
    mapping, start, buffer = market_paths(orders, levels, tape.market)
    np.save(dest / "positions.npy", buffer)
    np.savez_compressed(
        dest / "index.npz",
        events=events,
        codes=codes,
        when=when,
        sales=sales,
        days=src.days,
        start=start,
        mapping=mapping,
    )
    dump(
        dest / "audit.json",
        dict(
            region=region,
            stage=stage,
            events=len(events),
            plans=len(mapping),
            entries=mapping.size,
            unique=len(start) - 1,
            count=len(buffer),
            n_sellers=sales.shape[1],
            profiles=int(mapping.size * sales.shape[1]),
            first=primary,
            files={
                k: digest(dest / k)
                for k in (
                    "rules.csv",
                    "base.parquet",
                    "orders.csv",
                    "daily.csv",
                    "positions.npy",
                    "index.npz",
                )
            },
            source=digest(__file__),
        ),
    )
    print(
        len(start) - 1,
        len(buffer),
        mapping.size * sales.shape[1],
        round(perf_counter() - tic, 2),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--early", action="store_true")
    cli.add_argument("--stage", type=int, choices=(1, 2, 3), default=2)
    args = cli.parse_args()
    init()
    run(args.early, args.stage)


if __name__ == "__main__":
    main()

"""只改变两套共同市场门，双段全量重排，与仅改变当日开仓权的结果分开。"""

import argparse
from hashlib import sha256
from itertools import product
import json
from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import (
    bank,
    blend_grid as bg,
    catalog_source as cs,
    catalog_speed as fast,
    nested,
    rank_train as tr,
    relearn as rl,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = rl.DIR / "market"
SCORE = (25, 30, 35, 40, 45, 48, 49, 50, 51, 52, 55, 60, 65, 70)
COUNT = (40, 50, 60, 70, 75, 78, 79, 80, 81, 82, 85, 90, 100, 110, 120)
TARGET = 33


def masks(scores, counts):
    yield "base", 50, 80, 0, (scores >= 50) & (counts >= 80)
    for hot, n in product(SCORE, COUNT):
        yield "grid", hot, n, 0, (scores >= hot) & (counts >= n)
    for hot in SCORE:
        yield "score", hot, 0, 0, scores >= hot
    for n in COUNT:
        yield "count", 0, n, 0, counts >= n
    initial = (scores >= 50) & (counts >= 80)
    for day in range(1, 6):
        yield "later", 50, 80, day, np.r_[np.zeros(day, bool), initial[:-day]]


def data(early):
    x = rl.raw(early)
    prices = bg.sources("proxy" if early else "lagged")
    m = prices.market[["day", "score", "count"]].copy()
    del prices
    require(np.array_equal(m.day, x.days), "情绪日期未对齐")
    tape = cs.load(cs.DIR / rl.STAGES[0 if early else 1])
    require(
        np.array_equal(tape.days, x.days) and np.array_equal(tape.codes, x.codes),
        "价格与日期错位",
    )
    require(
        np.array_equal(tape.market[TARGET], (m.score >= 50) & (m["count"] >= 80)),
        "原始大盘门发生变动",
    )
    accept = SimpleNamespace(**vars(tape))
    accept.market = tape.market.copy()
    accept.market[TARGET] = True
    proposals = cs.plans(accept, x.book)
    changed = x.book.market.eq(TARGET).to_numpy()
    require(
        len(x.book) == 576
        and int(changed.sum()) == 144
        and set(x.book[changed].template) == {3, 6},
        "大盘门索引有变",
    )
    paths = rl.DIR / "control"
    with np.load(nested.read(paths, rl.STAGES[0 if early else 1] + ".npz")) as f:
        require(
            np.array_equal(f["names"], rl.PROFILES)
            and np.array_equal(f["days"], x.days),
            "原观察日历有变",
        )
        track = (f["routes"], f["high"])
    return x, m, proposals, changed, track


def market(data, mask, original=False):
    x, _, proposals, changed, _ = data
    ok = (~changed[:, None]) | mask[None, :]
    positions = [(np.where(ok, row, -1), np.where(ok, s, -1)) for row, s in proposals]
    if original:
        for (a, b), (c, d) in zip(x.view[3], positions, strict=True):
            require(np.array_equal(a, c) and np.array_equal(b, d), "未复现大盘过滤")
    return x.replacing(positions)


def stable(a, control, early):
    paths, high = control
    frames = []
    n = len(a.days)
    for year in range(2018, 2022) if early else range(2022, 2027):
        offset = max(0, int(a.days.searchsorted(str(year) + "0101")) - 1)
        results = tr.simulate(
            paths, np.broadcast_to(high, paths.shape), *a.prices, offset, n
        )
        frames.append(bank.summarize(results).assign(algo=rl.PROFILES, begin=year))
    return pd.concat(frames, ignore_index=True)


def compare(frame):
    x = frame[frame.study.eq("base") & frame.algo.eq("b_r1104") & frame.begin.eq(2022)]
    require(
        len(x) == 2
        and np.allclose(
            x[bank.DAILY].iloc[0], x[bank.DAILY].iloc[1], rtol=1e-11, atol=1e-11
        ),
        "完整重放与价格重放不一致",
    )


def run(part, total, first):
    tic = perf_counter()
    left, right = data(True), data(False)
    days = pd.concat([left[1], right[1]], ignore_index=True)
    boundary = len(left[1])
    schedules = {}
    desc = []
    for study, hot, n, delay, condition in masks(
        days.score.to_numpy(), days["count"].to_numpy()
    ):
        key = sha256(condition.tobytes()).hexdigest()[:20]
        schedules[key] = condition
        desc.append(
            dict(
                study=study,
                hot=hot,
                limit=n,
                delay=delay,
                key=key,
                past=int(condition[:boundary].sum()),
                recent=int(condition[boundary:].sum()),
            )
        )
    info = pd.DataFrame(desc)
    if part == 0:
        table(DIR / "periods.csv", days)
        table(DIR / "definition.csv", info)
    rows = []
    for i, (key, mask) in enumerate(schedules.items()):
        if first and i >= first:
            break
        if i % total != part:
            continue
        dest = DIR / key
        original = i == 0
        state = dest / "done.json"
        if state.exists():
            recorded = json.loads(state.read_bytes())
            require(
                recorded["code"] == digest(__file__)
                and all(digest(dest / k) == v for k, v in recorded["files"].items()),
                "候选试验有变",
            )
            z = pd.read_csv(dest / "outcomes.csv")
        else:
            a, b = (
                market(left, mask[:boundary], original),
                market(right, mask[boundary:], original),
            )
            fixed = pd.concat(
                [stable(a, left[-1], True), stable(b, right[-1], False)],
                ignore_index=True,
            )
            with fast.faster():
                updated, ballot = rl.replay(a, b, dest / "paths", original=original)
            z = pd.concat(
                [updated.assign(adaptive=True), fixed.assign(adaptive=False)],
                ignore_index=True,
            )
            table(dest / "outcomes.csv", z)
            dump(
                state,
                dict(
                    key=key,
                    files={
                        k: digest(dest / k)
                        for k in ("paths/audit.json", "outcomes.csv")
                    },
                    code=digest(__file__),
                ),
            )
        rows.append(z.assign(key=key))
        show = z[(z.algo == "b_r1104") & (z.begin == 2022)]
        print(
            i + 1,
            len(schedules),
            key,
            show.equity.round(3).tolist(),
            round(perf_counter() - tic, 1),
            flush=True,
        )
    if first:
        return
    report = info.merge(
        pd.concat(rows, ignore_index=True), on="key", validate="many_to_many"
    )
    if part == 0:
        compare(report)
    table(DIR / f"aggregate_{part}_{total}.csv", report)
    if total == 1:
        summarize(1)


def summarize(total):
    q = pd.concat(
        [pd.read_csv(DIR / f"aggregate_{i}_{total}.csv") for i in range(total)],
        ignore_index=True,
    )
    compare(q)
    n = len(pd.read_csv(DIR / "definition.csv"))
    require(
        len(q) == n * len(rl.PROFILES) * 9 * 2
        and not q.duplicated(
            ["study", "hot", "limit", "delay", "adaptive", "algo", "begin"]
        ).any(),
        "条件组合遗漏或重复",
    )
    table(DIR / "summary.csv", q)
    dump(
        DIR / "audit.json",
        dict(
            settings=n,
            unique=q.key.nunique(),
            rows=len(q),
            files={
                name: digest(DIR / name)
                for name in ("summary.csv", "periods.csv", "definition.csv")
            },
        ),
    )
    print(n, q.key.nunique(), len(q), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--first", type=int)
    cli.add_argument("--total", type=int, default=1)
    cli.add_argument("--part", type=int, default=0)
    cli.add_argument("--summary", action="store_true")
    args = cli.parse_args()
    init()
    require(0 <= args.part < args.total, "编号超出范围")
    if args.summary:
        summarize(args.total)
    else:
        run(args.part, args.total, args.first)


if __name__ == "__main__":
    main()

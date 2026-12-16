"""弱时改用不同策略的联合压力测试及按月区组重采样。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd

from . import (
    balance as ba,
    balance_focus as bf,
    bank,
    monthly_uncertainty as mu,
    nested,
    rank_choose as ch,
    rank_proof as rp,
    rank_train as tr,
    rank_uncertainty as ru,
    utility,
)
from .common import init, dump, table, digest
from ..settings import require

DIR = ba.DIR / "uncertainty"
STRESS = ba.DIR / "sensitivity"


def sensitivity():
    tic = perf_counter()
    q = ch.metadata()
    calendar = rp.clock()
    segments = []
    for early in (True, False):
        src = ba.prepare(q, early, calendar)
        tests = ba.scenarios(src, ba.YEARS[:4] if early else ba.YEARS[4:], bf.LOW)
        segments.append(tests)
    stress = pd.concat(segments, ignore_index=True)
    original = pd.read_parquet(nested.read(ba.DIR, "population.parquet"))
    keys = ["weak", "strong", "when", "begin"]
    current = stress[
        (stress.days == 0) & (stress.months == 0) & (stress.level == 0.25)
    ].set_index(keys)
    require(
        np.allclose(
            current[bank.DAILY],
            original.set_index(keys).loc[current.index, bank.DAILY],
            rtol=1e-10,
            atol=1e-10,
        ),
        "重复时变化",
    )
    _, benchmark = ba.fu.plane(q)
    for name in utility.CHOICES:
        stress["delta_" + name] = stress[name] - stress.begin.map(benchmark[name])
    table(STRESS / "switches.parquet", stress)
    variants = q[
        (q.kind == "R") & q.state.isin(["多头", "半数站上20日线", "涨跌停比至少二"])
    ]
    subset = original[original.weak.isin(variants.plan)].copy()
    related = subset.merge(
        variants, how="left", left_on="weak", right_on="plan", validate="many_to_one"
    )
    table(STRESS / "related.parquet", related)
    dump(
        STRESS / "audit.json",
        dict(
            size=len(stress),
            related=len(related),
            files={
                k: digest(STRESS / k) for k in ("switches.parquet", "related.parquet")
            },
        ),
    )
    print(len(stress), len(related), round(perf_counter() - tic, 2), flush=True)


def variants(x, year, start, guide, checks):
    for mode, gate in zip(ba.WHEN, ("full", "second"), strict=True):
        strong = x[gate]
        for high in ba.HIGH:
            fixed = x["path"][x["index"][high]]
            ref = guide[
                guide.begin.eq(year) & guide.when.eq(mode) & guide.strong.eq(high)
            ]
            require(
                len(ref) == len(x["path"])
                and np.array_equal(ref.weak, list(x["index"])),
                "排列错误",
            )
            for sl in ru.chunks(0, len(ref)):
                path = np.where(strong, fixed, x["path"][sl])
                highpct = np.broadcast_to(x["full"], path.shape)
                raw = tr.simulate(path, highpct, *x["info"], start, x["stop"])
                yield mode + "_" + high, sl.start, raw, ref.iloc[sl]
    tests, choices = ba.test_styles(x)
    for high in ba.HIGH:
        fixed = x["path"][x["index"][high]]
        weak = np.stack([x["path"][x["index"][low]] for low in bf.LOW])
        ref = checks[checks.begin.eq(year) & checks.strong.eq(high)]
        require(
            np.array_equal(ref.weak, np.tile(bf.LOW, len(tests))), "扰动订单排列异常"
        )
        for sl in ru.chunks(0, len(ref)):
            i = np.arange(sl.start, sl.stop)
            path = np.where(choices[i // len(weak)], fixed, weak[i % len(weak)])
            pct = np.broadcast_to(x["full"], path.shape)
            yield (
                "stress_" + high,
                sl.start,
                tr.simulate(path, pct, *x["info"], start, x["stop"]),
                ref.iloc[sl],
            )


def compare():
    q = ch.metadata()
    x = ba.prepare(q, False, rp.clock())
    require(x["before"] == 0, "近段错位")
    guide = pd.read_parquet(nested.read(ba.DIR, "population.parquet"))
    checks = pd.read_parquet(nested.read(STRESS, "switches.parquet"))
    for year in mu.YEARS:
        calendar, data, cut = ru.original(year, bf.DIR, bf.NAMES)
        start = ba.step(x, year)
        require(np.array_equal(x["days"][start + cut :], calendar.day), "总日历变化")
        expected = len(q) * 4 + len(bf.LOW) * len(ba.test_styles(x)[0]) * len(ba.HIGH)
        ru.execute(
            year,
            calendar,
            data,
            cut,
            bf.NAMES,
            variants(x, year, start, guide, checks),
            DIR / str(year),
            ru.ROUNDS,
            expected,
        )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("mode", choices=["stress", "compare", "joint"])
    cmd = cli.parse_args().mode
    init()
    if cmd == "stress":
        sensitivity()
    elif cmd == "compare":
        compare()
    else:
        ru.joint([("weak", DIR, 161232)], dest=DIR)


if __name__ == "__main__":
    main()

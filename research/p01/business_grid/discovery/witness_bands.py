"""宽度分界的迟滞、空窗和确认。继续持有的股票始终使用原来入场时的退出依据。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit
from . import (
    bank,
    decision_review as dr,
    decision_cross as dc,
    full_tape as ft,
    nested,
    pair_cross as pc,
    pair_clock as clock,
    rank_train as tr,
    witness_history as wh,
)
from .common import init, digest, table, dump
from ..settings import require

DIR = wh.DIR / "bands"
TARGETS = ("X0", "X3", "X63", "X66", "X473")
MAIN = "X66_1_0"


@njit(cache=True)
def gate(up, low, high, need, decay, sticky, delay):
    # -1 暂停，0 顺势，1 反弹。没有可用历史时保持空仓。
    out = np.full(len(up), -1, np.int8)
    last = -1
    first = second = age = 0
    for t in range(len(up) - delay):
        first = first + 1 if up[t] >= high else 0
        second = second + 1 if up[t] < low else 0
        age += 1
        if first >= need:
            last = 1
            age = 0
        elif second >= need:
            last = 0
            age = 0
        if age == 0 or (sticky and (decay == 0 or age <= decay)):
            out[t + delay] = last
    return out


def menu(v):
    # 临界区等票、前期信号确认、新委托暂停或保留状态若干交易日。
    for lo in range(35, 66):
        for hi in range(lo, 66):
            settings = (
                [("instant", 1, 0, 0)]
                if hi == lo
                else [("pause", 1, 0, 0), ("stick", 1, 0, 0)]
            )
            if hi > lo:
                settings.extend(("stick", 1, hold, 0) for hold in (1, 2, 3, 5))
            if lo >= 40 and hi <= 60:
                settings.extend(
                    (rule, n, 0, 0) for n in (2, 3, 5) for rule in ("stick", "pause")
                )
                settings.extend(("stick", 1, 0, day) for day in (1, 2, 3, 5))
            for kind, need, age, lag in settings:
                yield (
                    kind,
                    lo,
                    hi,
                    need,
                    age,
                    lag,
                    gate(v, lo / 100, hi / 100, need, age, kind == "stick", lag),
                )
    for n in (2, 3, 5, 8, 10, 20):
        wide = pd.Series(v).rolling(n).mean().to_numpy()
        for bound in range(35, 66):
            yield (
                "rolling",
                bound,
                bound,
                n,
                0,
                0,
                gate(wide, bound / 100, bound / 100, 1, 0, False, 0),
            )
    for value, key in ((1, "oversold"), (0, "impulse")):
        yield key, 0, 0, 0, 0, 0, np.full(len(v), value, np.int8)


def special(record):
    k, lo, hi, count, age, lag = record
    return (
        (k == "instant" and lo in [45, 48, 49, 50, 51, 52, 55])
        or (
            k in ("stick", "pause")
            and (
                (lo, hi) in [(49, 51), (48, 52), (45, 55), (49, 59), (40, 60), (50, 50)]
            )
            and count <= 2
            and age == 0
            and lag <= 1
        )
        or k in ("oversold", "impulse")
    )


def setup(z):
    whole = pd.concat(
        [
            pd.read_csv(nested.read(ft.DIR / tag, "market.csv"), dtype={"day": str})
            for tag in ["past", "recent"]
        ],
        ignore_index=True,
    )
    require(whole.day.is_monotonic_increasing and whole.day.is_unique, "开关日期重复")
    ix = np.searchsorted(whole.day.to_numpy(str), z.days)
    require(
        np.array_equal(whole.day.to_numpy()[ix], z.days)
        and np.allclose(whole.advance.to_numpy()[ix], z.frame.advance),
        "开关宽度有异",
    )
    items = []
    values = []
    for i, (*data, f) in enumerate(menu(whole.advance.to_numpy())):
        items.append([i, *data, special(data)])
        values.append(f[ix])
    cols = ["gate", "style", "low", "high", "period", "age", "lag", "watch"]
    legend = pd.DataFrame(items, columns=cols)
    masks = np.stack(values)
    center = legend[legend["style"].eq("instant") & legend.low.eq(50)].gate.item()
    band = legend[
        legend["style"].eq("stick")
        & legend.low.eq(49)
        & legend.high.eq(59)
        & legend.period.eq(1)
        & legend.age.eq(0)
        & legend.lag.eq(0)
    ].gate.item()
    require(
        np.array_equal(masks[center], z.switches[2])
        and np.array_equal(masks[band], z.switches[18]),
        "原状态不符",
    )
    return masks, legend, center, band


def synthesis(flags, first, second):
    return np.where(flags == 1, first, np.where(flags == 0, second, -1)).astype(
        np.int32
    )


def simulate(routes, prices, start, stop):
    v = tr.simulate(routes, np.ones_like(routes, bool), *prices, start, stop)
    return bank.summarize(v)


def marked(b, methods, paths, scores, start, year, idx):
    cases = paths[idx]
    raw = dr.history(b.z, b.pos, cases, start)
    book = pd.DataFrame({"algo": np.arange(len(cases)).astype(str)})
    tx, _ = dr.details(
        b.z,
        b.pos,
        cases,
        book,
        raw,
        scores[bank.DAILY].iloc[idx].to_numpy(),
        year,
        start,
    )
    pos = tx.algo.to_numpy(int)
    tx["gate"] = idx[pos]
    tx["algo"] = methods.algo
    return tx


def run(case, stage):
    now = perf_counter()
    root = DIR / case / stage
    b = wh.read(case, stage)
    z = b.z
    flags, legend, baseline, sticky = setup(z)
    result = []
    tickets = []
    old_table = pd.read_csv(nested.read(wh.destination(case), "performance.csv"))
    ids = legend[legend.watch].gate.to_numpy()
    base = b.methods[b.methods.source.isin(TARGETS)]
    for method in base.itertuples():
        paths = synthesis(flags, method.yes, method.no)
        for tag, (old, years, _) in pc.SAMPLES.items():
            if (stage == "past") != old:
                continue
            starts, stop = clock.aligned(z, tag)
            for yr, start in zip(years, starts, strict=True):
                score = pd.concat(
                    [
                        simulate(paths[i : i + 1024], b.pos.prices, start, stop)
                        for i in range(0, len(paths), 1024)
                    ],
                    ignore_index=True,
                )
                score["gate"] = np.arange(len(score), dtype=np.int32)
                result.append(score.assign(begin=yr, period=tag, algo=method.algo))
                if tag == stage and method.algo == MAIN:
                    tickets.append(marked(b, method, paths, score, start, yr, ids))
        print(
            stage, method.algo, len(flags), round(perf_counter() - now, 2), flush=True
        )
    root.mkdir(parents=True, exist_ok=True)
    data = pd.concat(result, ignore_index=True)
    tx = pd.concat(tickets, ignore_index=True)
    tests = []
    for rule, keys in (
        (baseline, {"X66", "X63", "X0", "X3"}),
        (sticky, {"X66", "X63", "X0", "X3"}),
    ):
        lookup = {"X66": "X120", "X63": "X117", "X0": "X54", "X3": "X57"}
        sample = data[
            (data.gate == rule)
            & (data.period == stage)
            & data.algo.str.split("_").str[0].isin(keys)
        ].copy()
        if rule == sticky:
            sample["algo"] = sample.algo.map(
                lambda n: lookup[n.split("_")[0]] + "_" + n.split("_", 1)[1]
            )
        joint = sample.merge(
            old_table,
            on=["algo", "begin"],
            suffixes=("", "_ref"),
            validate="one_to_one",
        )
        require(
            len(sample) == len(joint)
            and all(
                np.allclose(joint[k], joint[k + "_ref"], atol=1.0e-10, rtol=1.0e-10)
                for k in bank.DAILY
            ),
            "迟滞控制不符",
        )
        tests.append(len(joint))
    table(root / "gates.csv", legend)
    table(root / "orders.parquet", tx)
    table(root / "performance.parquet", data)
    np.savez_compressed(root / "masks.npz", days=z.days, gates=flags)
    dump(
        root / "audit.json",
        dict(
            case=case,
            stage=stage,
            source=digest(__file__),
            plans=len(data),
            ledger=len(tx),
            checks=sum(tests),
            files={
                name: digest(root / name)
                for name in [
                    "gates.csv",
                    "orders.parquet",
                    "performance.parquet",
                    "masks.npz",
                ]
            },
        ),
    )
    print(
        case,
        stage,
        len(data),
        len(tx),
        sum(tests),
        round(perf_counter() - now, 2),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("case", choices=dc.PRIMARY)
    cli.add_argument("stages", choices=["recent", "past"], nargs="+")
    args = cli.parse_args()
    init()
    for stage in args.stages:
        run(args.case, stage)


if __name__ == "__main__":
    main()

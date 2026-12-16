"""改变同分规则时，先从旧版观察账户重排，不对已知成交做事后删改。"""

import argparse
from contextlib import contextmanager
from dataclasses import replace
import gc
import json
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
import pandas as pd
from numba import njit

from . import (
    balance,
    balance_focus as bf,
    bank,
    continuity as ct,
    nested,
    rank_changes as rc,
    rank_focus as rf,
    rank_proof as rp,
    rank_records as rec,
    rank_train as tr,
    regime as rg,
    smooth,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = balance.DIR / "ties"
SEED = 2026121606


@njit
def select(values, types, threshold, lower, bonus, fixed, priority, scale):
    seats = np.full((2, len(values)), -1, np.int16)
    floor = np.rint(lower * scale)
    for t in range(len(values)):
        for k in range(2):
            leader = -1
            high = -1e25
            for j in priority:
                if k and seats[0, t] >= 0 and types[seats[0, t]] == types[j]:
                    continue
                if (
                    values[t, 0, j] <= -1.0e7
                    or np.rint(values[t, threshold, j] * scale) < floor
                ):
                    continue
                point = values[t, 0, j]
                if t and (seats[0, t - 1] == j or seats[1, t - 1] == j):
                    point += bonus
                grade = np.rint(point * scale)
                if grade > high:
                    leader = j
                    high = grade
            seats[k, t] = leader
        if fixed and t:
            if (seats[0, t - 1] >= 0 and seats[0, t - 1] == seats[1, t]) or (
                seats[1, t - 1] >= 0 and seats[1, t - 1] == seats[0, t]
            ):
                seats[0, t], seats[1, t] = seats[1, t], seats[0, t]
    return seats


@njit
def top5(values, types, priority, scale):
    winners = np.full((len(values), 5), -1, np.int16)
    for t in range(len(values)):
        for k in range(5):
            leader = -1
            score = -1e25
            for j in priority:
                if values[t, j] <= -1.0e7:
                    continue
                valid = True
                for p in range(k):
                    if types[winners[t, p]] == types[j]:
                        valid = False
                        break
                if valid:
                    point = np.rint(values[t, j] * scale)
                    if point > score:
                        leader = j
                        score = point
            if leader < 0:
                break
            winners[t, k] = leader
    return winners


@contextmanager
def use(preference, digits):
    if digits < 0:
        yield
        return
    priority = np.asarray(preference, np.int32).copy()
    require(
        np.array_equal(np.sort(priority), np.arange(len(priority))),
        "优先级不是完整排列",
    )
    scale = 10.0**digits

    def pick(values, types):
        return top5(values, types, priority, scale)

    def two(values, types, threshold, lower, bonus, fixed):
        return select(values, types, threshold, lower, bonus, fixed, priority, scale)

    with patch.object(smooth, "picks", pick), patch.object(ct, "choose", two):
        yield


def options(book):
    ids = np.arange(len(book))
    for digits in (-1, 10, 12, 8, 6):
        yield "原顺序", digits, ids
    yield "逆序", 10, ids[::-1]
    for mode in ("backed", "clear", "priority", "agree"):
        mask = book["mode"].to_numpy() == mode
        yield mode, 10, np.r_[ids[mask], ids[~mask]]
    rng = np.random.default_rng(SEED)
    for i in range(20):
        yield "随机" + str(i), 10, rng.permutation(ids)


def early(core):
    days, names, states = core.past[:3]
    spec = SimpleNamespace(book=core.spec.book, dates=days)
    now = core.previous
    flags = smooth.flags(now, 0)
    left = smooth.matrix(now, spec.book, days, 0)[:, :2]
    center = ct.planned(spec, now, 0)
    templates = spec.book.template.to_numpy()
    shape = pd.factorize(spec.book.setup)[0]
    points = ct.slices(days, "每月", 0)
    base = rg.raw(now, points, 0)
    current = []
    for i in range(len(names)):
        signals = [rg.raw(core.series[i, sign], points, 0) for sign in (True, False)]
        plans, refs = rg.order(
            base,
            *signals,
            templates,
            shape,
            points,
            len(days),
            states[:, i],
            np.r_[False, states[:-1, i]],
        )
        if i == 0:
            benchmark = refs.reshape(-1, len(rg.SOFT), len(rg.MARGIN), 2, len(days))[
                :, 0
            ].reshape(-1, 2, len(days))
        current.append(plans)
    return np.concatenate([left, center, *current, benchmark]), flags


def prior(core, source, original):
    schema, flags = early(core)
    require(np.array_equal(source["flags"], flags), "预热开关变化")
    if original:
        require(np.array_equal(source["order"], schema), "原始排位缺失")
        return core, 0
    delta = int(np.count_nonzero(schema != source["order"]))
    keys = core.policy[["group", "gate"]].to_numpy(np.int32)
    updated = dict(source, flags=flags, order=schema)
    results = []
    for i in (0, 1):
        full = rec.histories(updated, keys, i)
        results.append(tuple(np.ascontiguousarray(t[:, -481:]) for t in full))
        del full
    return replace(core, histories=results), delta


def governance(core, radio, rough, gate, codes):
    dates = core.present[0]
    policy, full = bf.route(core, rough, gate, radio)
    raw, large = rc.route(core, rough, gate, radio)
    require(np.array_equal(full, large), "比例变化")
    labels = (*bf.NAMES, *rf.WATCH)
    orders = np.vstack([policy, raw])
    values = []
    transactions = []
    prices = (*core.present[3][1], *core.present[4:])
    n = len(dates)
    for year in range(2022, 2027):
        start = max(0, dates.searchsorted(str(year) + "0101") - 1)
        data = tr.simulate(
            orders, np.broadcast_to(full, orders.shape), *prices, start, n
        )
        z = bank.summarize(data).assign(algo=labels, begin=year)
        values.append(z)
        if year == 2022:
            for j, label in enumerate(labels):
                tx = rc.recheck(
                    orders[j],
                    full,
                    prices,
                    start,
                    dates,
                    codes,
                    z.loc[j, bank.DAILY].to_numpy(float),
                )
                transactions.extend(dict(algo=label, **t) for t in tx)
    return (
        pd.concat(values, ignore_index=True),
        pd.DataFrame(transactions),
        orders,
        full,
    )


def run(limit):
    start = perf_counter()
    from ..peers import load_panel

    codes = np.array(load_panel()[0].codes)
    core = rc.assets()
    meta, old = rec.source(True)
    require(core.policy.equals(meta), "旧池变更")
    baseline = rp.clock()
    prior_scores = pd.concat(
        [pd.read_csv(nested.read(path, "comparison.csv")) for path in [rf.DIR, bf.DIR]],
        ignore_index=True,
    )
    original = baseline[baseline["update"].isin(core.present[0])].reset_index(drop=True)
    settings = list(options(core.spec.book))
    header = {v.__name__: digest(v.__file__) for v in (ct, rg, smooth, bf, rc)}
    header["this"] = digest(__file__)
    estimates = []
    reference = None
    for i, (name, digits, preferred) in enumerate(settings):
        if limit and i >= limit:
            break
        dest = DIR / str(i)
        if (dest / "audit.json").is_file():
            info = json.loads((dest / "audit.json").read_bytes())
            require(
                info["hashes"] == header
                and info["digits"] == digits
                and info["order"] == name,
                "并列设置改变",
            )
            scores = pd.read_csv(nested.read(dest, "performance.csv"))
            with np.load(nested.read(dest, "orders.npz")) as f:
                require(np.array_equal(preferred, f["priority"]), "优先顺序改变")
                actions = f["routes"]
        else:
            with use(preferred, digits):
                updated, past = prior(core, old, i == 0)
                rough, gate = rc.schedule(updated, core.present)
            require(np.array_equal(gate, core.flags), "开关变化")
            radio = rc.consensus(updated, core.present, rough, gate)
            scores, trades, actions, full = governance(core, radio, rough, gate, codes)
            if i == 0:
                require(np.array_equal(rough, core.layout), "原规则排列偏差")
                aligned = prior_scores.set_index(["algo", "begin"]).loc[
                    scores.set_index(["algo", "begin"]).index
                ]
                require(
                    np.allclose(
                        aligned[bank.DAILY],
                        scores[bank.DAILY],
                        rtol=1.0e-10,
                        atol=1.0e-10,
                    ),
                    "原收益不同",
                )
                reference = actions
            recent = int(np.count_nonzero(rough != core.layout))
            changed = (actions != reference).sum(axis=1)
            diffs = int((radio.second != original.second).sum())
            limits = int(
                (
                    (radio.positive > 0.25 + 1e-12)
                    != (original.positive > 0.25 + 1e-12)
                ).sum()
            )
            scores = scores.assign(
                scenario=i,
                order=name,
                digits=digits,
                past=past,
                recent=recent,
                rank_changes=diffs,
                weight_changes=limits,
                different=np.tile(changed, 5),
            )
            table(dest / "performance.csv", scores)
            table(dest / "calendar.csv", radio)
            table(dest / "trades.parquet", trades)
            np.savez_compressed(
                dest / "orders.npz", routes=actions, full=full, priority=preferred
            )
            dump(
                dest / "audit.json",
                dict(
                    hashes=header,
                    digits=digits,
                    order=name,
                    files={
                        k: digest(dest / k)
                        for k in (
                            "orders.npz",
                            "performance.csv",
                            "calendar.csv",
                            "trades.parquet",
                        )
                    },
                ),
            )
            del updated, rough
            gc.collect()
        if i == 0:
            reference = actions
        estimates.append(scores)
        print(
            i,
            name,
            digits,
            scores.different.iat[0],
            scores.combined.iat[0],
            round(perf_counter() - start, 1),
            flush=True,
        )
    if not limit:
        combined = pd.concat(estimates, ignore_index=True)
        table(DIR / "comparison.csv", combined)
        dump(
            DIR / "audit.json",
            dict(
                tests=len(settings),
                seed=SEED,
                total=len(combined),
                files={"comparison.csv": digest(DIR / "comparison.csv")},
            ),
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    init()
    run(args.limit)


if __name__ == "__main__":
    main()

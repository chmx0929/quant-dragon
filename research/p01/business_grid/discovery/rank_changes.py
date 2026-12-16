"""改变股票归属或对照层之后，同时重算两名账户、相对优势和绝对仓位。"""

import argparse
from dataclasses import dataclass
import json
from time import perf_counter
from types import SimpleNamespace

import numpy as np
import pandas as pd
from . import (
    bank,
    continuity as ct,
    nested,
    rank_focus as rf,
    rank_proof as rp,
    rank_records as rec,
    rank_sources as src,
    rank_train as tr,
    regime as rg,
    single_rank as sr,
    smooth,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = src.DIR / "analysis"
LABELS = ("同时重算", "保持名次开关", "只更改名次开关")
SCENARIOS = ("0", "1", "2")


def blocks(keys, order, flags, source, side):
    data = dict(order=order, flags=flags, args=source)
    return rec.histories(data, keys, side)


@dataclass
class Core:
    past: tuple
    present: tuple
    policy: pd.DataFrame
    layout: np.ndarray
    flags: np.ndarray
    original: np.ndarray
    full: np.ndarray
    previous: list
    series: dict
    histories: list
    spec: object


def assets():
    a = rg.historical(True)
    b = rg.historical(False)
    old = rg.shadow(a, None)
    previous = old.copy()
    prep = {}
    for k in range(len(a[1])):
        for side in (True, False):
            prep[k, side] = rg.shadow(a, (k, side))
    q, source = rec.source(True)
    meta, order, flags, dates = sr.schedules(False)
    require(
        meta[~meta.keep_slot].reset_index(drop=True).equals(q)
        and np.array_equal(dates, b[0]),
        "名单变化",
    )
    keys = q[["group", "gate"]].to_numpy(np.int32)
    previous_records = []
    for side in [0, 1]:
        history = rec.histories(source, keys, side)
        previous_records.append(
            tuple(np.ascontiguousarray(x[:, -481:]) for x in history)
        )
        del history
    _, path, full = rf.build(False)
    spec = pd.read_csv(rg.DIR.parent / "switch/technical/experts.csv")
    require(len(spec) == 576 and a[1] == b[1], "特征变化")
    return Core(
        a,
        b,
        q,
        order,
        flags,
        path[: len(rf.WATCH)],
        full,
        previous,
        prep,
        previous_records,
        SimpleNamespace(book=spec, dates=b[0]),
    )


def schedule(core, source):
    days, names, states = source[:3]
    now = rg.shadow(source, None)
    all0 = smooth.stitching(core.previous, now)
    prefix = len(core.past[0])
    pts = ct.slices(days, "每月", prefix)
    flags = smooth.flags(all0, prefix)
    first = smooth.matrix(all0, core.spec.book, days, prefix)[:, :2]
    second = ct.planned(core.spec, all0, prefix)
    templates = core.spec.book.template.to_numpy()
    shapes = pd.factorize(core.spec.book.setup)[0]
    common = rg.raw(all0, pts, prefix)
    plans = []
    for k in range(len(names)):
        both = []
        for side in (True, False):
            special = smooth.stitching(
                core.series[k, side], rg.shadow(source, (k, side))
            )
            both.append(rg.raw(special, pts, prefix))
        yesterday = np.r_[core.past[2][-1, k], states[:-1, k]]
        levels, base = rg.order(
            common, *both, templates, shapes, pts, len(days), states[:, k], yesterday
        )
        if k == 0:
            origin = base.reshape(-1, len(rg.SOFT), len(rg.MARGIN), 2, len(days))[
                :, 0
            ].reshape(-1, 2, len(days))
        plans.append(levels)
    return np.concatenate([first, second, *plans, origin]), flags


def consensus(core, source, order, flags):
    days = source[0]
    points, ends = rec.calendar(days, 481)
    keys = core.policy[["group", "gate"]].to_numpy(np.int32)
    arguments = (*source[3][1], source[4], source[5], 0, len(days))
    observations = np.empty((2, len(keys), len(points), 4))
    for first in range(0, len(keys), 4096):
        part = keys[first : first + 4096]
        for side in (0, 1):
            recent = blocks(part, order, flags, arguments, side)
            old = tuple(v[first : first + len(part)] for v in core.histories[side])
            history = smooth.stitching([old], [recent])[0]
            out = rec.reverse(*history, ends, np.array([480]))[:, :, 0]
            observations[side, first : first + len(part)] = out
    groups = core.policy.kind.to_numpy()
    rows = []
    for i, t in enumerate(points):
        stats = rp.aggregate(observations[:, :, i], groups)
        bound = days[t] if i else core.past[0][-1]
        rows.append(dict(update=days[t], through=bound, **stats))
    return pd.DataFrame(rows)


def route(core, order, flags, radio):
    picked = core.policy.set_index("plan").loc[list(rf.WATCH)]
    t = np.arange(len(core.present[0]))
    settings = order[picked.group]
    state, high = tr.masks(core.present[0], radio)
    methods = settings[:, state[0].astype(int), t]
    valid = flags[picked.gate.to_numpy()[:, None], methods, t] & (methods >= 0)
    return np.where(valid, methods, -1).astype(np.int16), high[0]


def recheck(plan, large, price, begin, days, codes, expected):
    picks, sold, opening, mark = price
    hold = None
    pending = None
    due = -1
    budget = 1.0
    cash = budget
    total = budget
    n = w = 0
    peak = 1.0
    dd = 0.0
    trades = []
    for t in range(begin, len(days)):
        if pending is not None:
            j, spent, due0, record = pending
            if due0 >= 0:
                require(due0 > t and hold is None and opening[t, j] > 0, "交易时点有误")
                due = due0
                hold = (j, spent / opening[t, j], spent, record)
                cash -= spent
                record["entry"] = days[t]
            pending = None
        if due == t:
            j, units, cost, record = hold
            amount = units * opening[t, j]
            cash += amount
            n += 1
            w += int(amount > cost * (1.0 + 1e-12))
            record.update(exit=days[t], net=amount / cost - 1)
            hold = None
            due = -1
        if hold is None:
            selected = int(plan[t])
            j = int(picks[selected, t]) if selected >= 0 else -1
            if j >= 0:
                rate = 1.0 if large[t] else 0.5
                record = dict(
                    signal=days[t],
                    code=codes[j],
                    entry="",
                    exit="",
                    expert=selected,
                    quota=rate,
                    net=np.nan,
                )
                trades.append(record)
                pending = (j, cash * rate, sold[selected, t], record)
            total = cash
        else:
            j, units, cost, record = hold
            total = cash + units * mark[t, j]
        peak = max(peak, total)
        dd = max(dd, 1 - total / peak)
    require(
        np.allclose([n, w, total, dd], expected, atol=1e-10, rtol=1e-10), "逐单复核有误"
    )
    return trades


def evaluate(core, positions, radio, baseline, original, codes):
    source = (*core.present[:3], positions, *core.present[4:])
    order, flags = schedule(core, source)
    dates = source[0]
    if original:
        require(
            np.array_equal(core.layout, order) and np.array_equal(flags, core.flags),
            "原始全体排序不同",
        )
    ballot = consensus(core, source, order, flags)
    if original:
        cols = ["share", "positive"]
        require(
            np.allclose(
                ballot[cols],
                radio[radio["update"].isin(dates)][cols],
                rtol=1.0e-11,
                atol=1.0e-11,
                equal_nan=True,
            ),
            "名次观察错位",
        )
    frames = []
    details = []
    plans = []
    n = len(dates)
    for i, (x, y, flags0, polls) in enumerate(
        [
            (source, order, flags, ballot),
            (source, order, flags, radio),
            (core.present, core.layout, core.flags, ballot),
        ]
    ):
        method, full = route(core, y, flags0, polls)
        plans.append(np.hstack([method.T, full.astype(np.int16)[:, None]]))
        if original:
            require(
                np.array_equal(method, core.original)
                and np.array_equal(full, core.full),
                "原拟单策略或比例变化",
            )
        quotes = (*x[3][1], *x[4:])
        high = np.broadcast_to(full, method.shape)
        for year in range(2022, 2027):
            start = max(0, dates.searchsorted(str(year) + "0101") - 1)
            nav = tr.simulate(method, high, *quotes, start, n)
            metrics = bank.summarize(nav).assign(
                algo=rf.WATCH, begin=year, channel=LABELS[i]
            )
            if original:
                control = (
                    baseline[baseline.begin == year]
                    .set_index("algo")
                    .loc[list(rf.WATCH)]
                )
                require(
                    np.allclose(
                        metrics[bank.DAILY], control[bank.DAILY], atol=1e-10, rtol=1e-10
                    ),
                    "原始回报无法复现",
                )
            frames.append(metrics)
            if year == 2022:
                for j, name in enumerate(rf.WATCH):
                    tx = recheck(
                        method[j],
                        full,
                        quotes,
                        start,
                        dates,
                        codes,
                        metrics.loc[j, bank.DAILY].to_numpy(float),
                    )
                    if tx:
                        details.append(
                            pd.DataFrame(tx).assign(algo=name, channel=LABELS[i])
                        )
    return (
        ballot,
        pd.concat(frames, ignore_index=True),
        pd.concat(details, ignore_index=True),
        np.stack(plans),
    )


def run(limit):
    from ..peers import load_panel

    tic = perf_counter()
    listing = pd.read_csv(nested.read(src.DIR / "source", "list.csv"))
    variants = listing.drop_duplicates("sha").reset_index(drop=True)
    core = assets()
    p = load_panel()[0]
    codes = np.array(p.codes)
    del p
    radio = rp.clock()
    baseline = pd.read_csv(nested.read(rf.DIR, "comparison.csv"))
    print("init", len(variants), round(perf_counter() - tic, 2), flush=True)
    estimates = []
    for i, row in enumerate(variants.itertuples()):
        if limit and i >= limit:
            break
        dest = DIR / row.sha[:16]
        stamp = dest / "audit.json"
        if stamp.exists():
            meta = json.loads(stamp.read_bytes())
            require(
                meta["data"] == row.sha
                and meta["code"] == digest(__file__)
                and all(
                    digest(dest / key) == value for key, value in meta["files"].items()
                ),
                "来源或检验方式改变",
            )
            scores = pd.read_csv(dest / "performance.csv")
        else:
            label, positions = src.get(row.category, row.trial)
            require(
                src.checksum(positions) == row.sha and label == row.label, "组合不匹配"
            )
            switches, scores, details, plans = evaluate(
                core, positions, radio, baseline, i == 0, codes
            )
            table(dest / "months.csv", switches)
            table(dest / "performance.csv", scores)
            table(dest / "ledger.parquet", details)
            np.savez_compressed(dest / "signals.npz", plans=plans, days=core.present[0])
            dump(
                stamp,
                dict(
                    data=row.sha,
                    code=digest(__file__),
                    files={
                        k: digest(dest / k)
                        for k in (
                            "months.csv",
                            "performance.csv",
                            "ledger.parquet",
                            "signals.npz",
                        )
                    },
                ),
            )
        estimates.append(scores.assign(sha=row.sha))
        print(
            i + 1,
            row.category,
            row.trial,
            row.label,
            len(scores),
            round(perf_counter() - tic, 2),
            flush=True,
        )
    if not limit:
        results = listing.merge(
            pd.concat(estimates, ignore_index=True), on="sha", validate="many_to_many"
        )
        require(
            len(results) == len(listing) * len(rf.WATCH) * 5 * len(LABELS), "结果不完整"
        )
        table(DIR / "comparisons.csv", results)
        dump(
            DIR / "audit.json",
            dict(
                count=len(results),
                unique=len(variants),
                files={"comparisons.csv": digest(DIR / "comparisons.csv")},
            ),
        )


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--limit", type=int, default=0)
    run(cli.parse_args().limit)


if __name__ == "__main__":
    main()

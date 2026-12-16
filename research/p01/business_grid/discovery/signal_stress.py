"""独立信号名次在市场、窗口、参数、风险口径改变后的分段重算。"""

import argparse
from time import perf_counter
from itertools import product
import numpy as np
import pandas as pd
from . import (
    catalog_change as cc,
    joint_grade as jg,
    joint_input as ji,
    issue_runner as ir,
    signal_variants as sv,
    signal_history as sh,
    settlement_catalog as sc,
    signal_transfer as st,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = sv.DIR


def raw(d, side, a, b, mask):
    width = np.where(d.rules.template == 3, a, b)
    i = pd.Index(d.widths).get_indexer(width)
    indices = np.arange(len(width))
    cols = d.columns
    v = []
    for u, (p, s) in enumerate(side.view[3]):
        q, r = p.copy(), s.copy()
        q[cols] = np.where(mask, d.picks[i, u, indices], -1)
        r[cols] = np.where(mask, d.sold[i, u, indices], -1)
        v.append((q, r))
    return side.replacing(v)


def jobs(task, x, y):
    left, right = ji.load(True), ji.load(False)
    report = pd.concat([left.report, right.report], ignore_index=True)
    plans, market = jg.markets(report)
    m = market[plans.key.iat[0]]
    if task == "market":
        variants = [(name, 10, 10, group) for name, group in market.items()]
        methods = plans
    elif task == "dates":
        valid = (
            (report.score >= 49)
            & (report["count"] >= 79)
            & ((report.score <= 50) | (report["count"] <= 80))
        )
        variants = [("base", 10, 10, m)]
        masks = [dict(key="base", score=-1, limit=-1)]
        for j in np.flatnonzero(valid):
            day = report.day.iat[j]
            c = m.copy()
            c[j] = not c[j]
            variants.append((day, 10, 10, c))
            masks.append(
                dict(key=day, score=report.score.iat[j], limit=report["count"].iat[j])
            )
        methods = pd.DataFrame(masks)
    elif task == "width":
        options = [(a, b) for a, b in product(ji.WIDTHS, repeat=2)]
        options.sort(key=lambda p: abs(p[0] - 10) + abs(p[1] - 10))
        variants = [(str(a) + "_" + str(b), a, b, m) for a, b in options]
        methods = pd.DataFrame(
            [dict(key=k, first=a, second=b) for k, a, b, _ in variants]
        )
    else:
        raise ValueError(task)

    def changed():
        split = len(x.days)
        for key, a, b, group in variants:
            yield (
                key,
                raw(left, x, a, b, group[:split]),
                raw(right, y, a, b, group[split:]),
                (3, 6),
            )

    return methods, changed()


def catalogs():
    (a, b) = sc.inputs()
    q, cases = cc.source()
    anchor = cases[q.key.iat[0]]

    def candidates():
        for k, values in cases.items():
            templates = np.flatnonzero((values != anchor).any(axis=1))
            if not len(templates):
                templates = np.array([3, 6])
            yield k, cc.build(a, values), cc.build(b, values), templates

    return a[0], b[0], q, candidates()


def risk(task, x, y):
    if task == "formal":
        from . import announced_replay as ar

        folder = ar.DIR
    else:
        folder = ir.DIR / "complete"
    q = pd.read_csv(folder / "comparison.csv").drop_duplicates("case")[["case", "risk"]]
    q["key"] = q.case.astype(str)

    def matches():
        for key in q.key:
            yield (
                key,
                ir.load(folder / key / "past", x),
                ir.load(folder / key / "recent", y),
                tuple(range(8)),
            )

    return q, matches()


def perform(task, limit=0):
    tic = perf_counter()
    if task == "catalog":
        x, y, q, stream = catalogs()
    else:
        x, y = sh.original(True), sh.original(False)
        q, stream = (
            risk(task, x, y) if task in ("issue", "formal") else jobs(task, x, y)
        )
    z = sv.setup(x, y)
    root = DIR / (task if not limit else task + "_trial")
    trials = q.key.nunique()
    table(root / "methods.csv", q)
    table(root / "profiles.csv", z.params)
    blocks = []
    audits = []
    n = 0
    for i, (key, a, b, tags) in enumerate(stream):
        if limit and i >= limit:
            break
        if i == 0:
            require(
                all(
                    np.array_equal(u, p) and np.array_equal(v, r)
                    for s, j in ((a, x), (b, y))
                    for (u, v), (p, r) in zip(s.view[3], j.view[3], strict=True)
                ),
                "原始入场未复现",
            )
        scores = sv.perform(z, a, b, tags, check=i == 0)
        if i in (1, 6, 67, 303, 700) or i == trials - 1:
            fresh = sv.setup(a, b, check=False)
            require(
                np.array_equal(
                    scores, sv.apply(fresh, a, b, fresh.grades, fresh.flags)
                ),
                "局部改动和全量有异",
            )
            audits.append(key)
        view = pd.DataFrame(scores.reshape(-1, 4), columns=["n", "w", "equity", "dd"])
        view["serial"] = np.repeat(z.params.serial.to_numpy(), 9)
        view["begin"] = np.tile(np.arange(2018, 2027), len(z.params))
        view["key"] = key
        view["win"] = view.w / view.n.replace(0, np.nan)
        blocks.append(view)
        n += 1
        if i % 10 == 0 or n == trials:
            print(
                n,
                trials,
                key,
                scores[3, 4].round(4).tolist(),
                round(perf_counter() - tic, 2),
                flush=True,
            )
    summary = utility.annotate(pd.concat(blocks, ignore_index=True))
    require(
        n == min(limit or trials, trials) and summary.key.nunique() == n,
        "未遍历全部情景",
    )
    table(root / "scores.parquet", summary)
    dump(
        root / "audit.json",
        dict(
            profiles=len(z.params),
            trials=n,
            source=digest(__file__),
            validation=audits,
            engine=digest(sv.__file__),
            definitions=digest(st.__file__),
            files={
                p: digest(root / p)
                for p in ["methods.csv", "profiles.csv", "scores.parquet"]
            },
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "task", choices=["market", "dates", "width", "catalog", "issue", "formal"]
    )
    cli.add_argument("--limit", type=int, default=0)
    args = cli.parse_args()
    init()
    perform(args.task, args.limit)


if __name__ == "__main__":
    main()

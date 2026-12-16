"""可按年截断的三项综合优化。只在现金、逐笔输赢和逐日净值的时间边界内评分。"""

import argparse
from contextlib import contextmanager, nullcontext
import gc
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from numba import njit
import pandas as pd

from ..settings import require
from . import (
    assessment,
    breadth,
    exits,
    gross,
    gross_verify,
    gross_sweep as gs,
    industry_test,
    manual,
    panel,
    prior_grid as pg,
    prior_features as pf,
    recipes,
    sweep,
    tradepack,
    utility,
)
from .common import init, table, digest

OBJ = tuple(
    [f"pick{k}" for k in range(22, 27)]
    + [f"{n}{k}" for k in range(24, 27) for n in ("gain", "hit", "safe")]
)
COUNTS = (
    "closed",
    "better",
    "positive_majority",
    "less_dd",
    "higher_win",
    "zero",
    "total",
)
BODY = Path(__file__).with_name("blend_body.cuh")
EARLY = ("prior", "proxy")


@njit(cache=True, inline="always")
def assign(s, y, nav, n, w, dd):
    if n > 0 and nav > 0:
        pick = utility.scores(nav, n, w, dd)
        s[y] = 1024.0 + np.rint(pick[0] * 1e8) * 1e-8
        if y >= 2:
            for j in range(3):
                s[5 + 3 * (y - 2) + j] = 1024.0 + np.rint(pick[1 + j] * 1e8) * 1e-8


@njit(cache=True)
def assess(future, sell, params):
    ids, sales, curves, marks, cuts, when, _, __, ref, first = params
    cash = peak = 1.0
    dd = 0.0
    n = w = 0
    e = future[0]
    score = np.full(14, -1.0, np.float64)
    for y in range(5):
        day = cuts[y] if y < 4 else len(future) - 1
        while e >= 0:
            loc = ids[e, sell]
            d = sales[loc]
            if d > day:
                break
            a = curves[loc]
            dd = max(dd, a[3], 1 - cash * a[1] / peak)
            peak = max(peak, cash * a[2])
            cash *= a[0]
            if d < len(future) - 1:
                w += int(a[0] > 1 + 1e-12)
                n += 1
            e = future[d] if cash > 0 else -1
        end = cash
        loss = dd
        if e >= 0 and when[e] < day:
            cut = marks[4 * e + y]
            loss = max(loss, cut[3], 1 - cash * cut[1] / peak)
            end *= cut[0]
        if y >= first:
            assign(score, y, end, n, w, loss)
    counts = np.array(
        [
            n > 0,
            cash > ref[0] + 1e-10,
            2 * w > n,
            n > 0 and dd < ref[1] - 1.0e-12,
            n > 0 and w > ref[2] * n + 1.0e-12,
            cash == 0,
            True,
        ],
        np.int32,
    )
    return score, counts


@njit(cache=True)
def best(row, gate, cap, level, data):
    future = tradepack.next_entries(row, level, gate, cap)
    scores = np.full(14, -1.0, np.float64)
    winners = np.full(14, -1, np.int32)
    counts = np.zeros(7, np.int32)
    for sell in range(data[0].shape[1]):
        x, items = assess(future, sell, data)
        counts += items
        for i in range(14):
            if x[i] > scores[i]:
                scores[i] = x[i]
                winners[i] = sell
    return scores, winners, counts


def manual_scores(v, ref, first, model):
    n = w = 0
    eq = 1.0
    scores = np.full(14, -1.0)
    for y in range(5):
        label = str(first + y) + "_"
        eq *= v[label + "equity"]
        n += v[label + "n"]
        w += v[label + "w"]
        if y >= int(model) and n > 0 and eq > 0:
            mean = 10.0 * (w - n / 2) / (n + 20)
            log = float(np.log2(eq))
            dd = 10.0 * v["upto" + str(y)]
            b = log + mean - dd
            scores[y] = 1024.0 + round(b, 8)
            if y >= 2:
                for i, e in enumerate([log, mean, -dd]):
                    scores[5 + 3 * (y - 2) + i] = 1024.0 + round(b + e, 8)
    return scores


def dest():
    return gross.DIR / "blend"


def entries(mode, scope, kind):
    if kind in EARLY:
        return pf.ENTRIES / scope / mode
    return gs.entries(mode, scope, kind)


def sources(kind):
    if kind in EARLY:
        a = pf.assets()
        if kind == "proxy":
            path = breadth.DIR / "daily.csv"
            meta = json.loads((breadth.DIR / "summary.json").read_bytes())
            require(digest(path) == meta["sha"], "情绪代理数据有变")
            obs = pd.read_csv(path, dtype={"day": str})
            require(obs.day.tolist() == a.market.day.tolist(), "代理日期未对齐")
            a.market[["score", "count"]] = obs[["score", "count"]].astype(int)
        return a
    if kind == "industry":
        return industry_test.load()
    return panel.assets()


def compatible_control(scope, model=False):
    """严版对照按起始年存放，取 2022 持续账户，沿用原模拟器的跨年截取口径。"""
    if not model or not (gross.DIR / "fixed/controls.csv").is_file():
        return gs.base(scope, model)
    from . import metrics

    require(scope == "all", "严版仅有严格股票池对照")

    def read(name):
        frame = pd.read_parquet(gross.DIR / f"fixed/{name}.parquet")
        return frame[(frame.algo == "online") & (frame.begin == 2022)].reset_index(
            drop=True
        )

    daily = read("accounts")
    require(len(daily) == 1192 and daily.day.is_monotonic_increasing, "对照跨年截取")
    ref = metrics.period(daily, read("orders"), "20230101")
    result = gs.base(scope)
    result.vector[:3] = [ref["equity"], ref["dd"], ref["win"]]
    return result


@contextmanager
def active(kind):
    early = kind in EARLY
    with (
        pg.activate() if early else nullcontext(),
        industry_test.apply() if kind == "industry" else nullcontext(),
        patch.object(gs, "BODY", BODY),
        patch.object(gs, "OBJ", OBJ),
        patch.object(gs, "STATS", COUNTS),
        patch.object(gs, "source", pg.CUDA),
        patch.object(gs, "assess", assess),
        patch.object(gross_verify, "manual_scores", manual_scores),
        patch.object(tradepack, "boundary", pg.yearly),
        patch.object(
            recipes,
            "markets",
            pf.FULL_MARKET if kind != "prior" else pf.restrict_market,
        ),
        patch.object(exits, "grid", pg.EXITS if kind != "prior" else pg.restrict_grid),
        gs.activate(
            control=pg.control if early else compatible_control,
            query=entries,
            folder=dest(),
        ),
        patch.object(assessment, "winner", best),
    ):
        yield


def run(opt):
    init()
    a = sources(opt.kind)
    first = 2017 if opt.kind in EARLY else 2022
    opt.backend = "gpu"
    with active(opt.kind):
        ac = manual.Account(a)
        for mode in opt.modes:
            if opt.task in ("sweep", "both"):
                sweep.run(a, mode, opt)
            if opt.task in ("check", "both") and opt.limit == 0:
                folder = dest() / "sweeps" / opt.pool / opt.kind / mode
                gross_verify.attach(
                    a,
                    ac,
                    mode,
                    opt.pool,
                    opt.kind,
                    folder,
                    entries(mode, opt.pool, opt.kind),
                    opt.sample,
                    first=first,
                )
                summary = pd.read_csv(
                    folder / "report.csv", float_precision="round_trip"
                )
                summary["objective"] = (
                    summary.objective.map(pg.year_name)
                    if first == 2017
                    else summary.objective
                )
                table(folder / "chronology.csv", utility.annotate(summary))
            gc.collect()


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["sweep", "check", "both"])
    c.add_argument("--modes", nargs="+", default=list(pf.ELIGIBLE))
    c.add_argument("--kind", default="lagged")
    c.add_argument("--pool", default="all")
    c.add_argument("--batch", type=int, default=128)
    c.add_argument("--limit", type=int, default=0)
    c.add_argument("--sample", type=int, default=147)
    run(c.parse_args())

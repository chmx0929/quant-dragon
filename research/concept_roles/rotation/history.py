"""全历史描述与风险过滤。此处会读已知的 2026 年，不参与两项主检验。"""

from __future__ import annotations

import argparse
from copy import copy
from time import perf_counter

import numpy as np
import pandas as pd
from numba import set_num_threads

from . import account, candidates, coverage, features, grid
from .common import OUT, POOLS, START, END, SIDE, panel, read, window

HIST = OUT / "history"
YEARS = (*coverage.YEARS, 2026)


def distress(p):
    """完全在信号日收盘可知的风险线。未知涨跌停幅度不以固定 10% 补齐。"""
    down = (p.close <= p.floor + 1e-8) & p.bounded
    sealed = down & (p.high <= p.floor + 1e-8)
    recent = features.rolling(down.astype(float), 5, "sum") >= 2
    return {
        "prior_down": down,
        "two_lowers": recent,
        "locked_down": sealed,
        "raw2": p.close < 2,
        "raw3": p.close < 3,
        "raw5": p.close < 5,
        "safety": (p.close < 3) | recent | sealed,
    }


def protected(z, flag="safety"):
    new = copy(z)
    new.eligible = z.eligible & ~distress(z.p)[flag]
    return new


def scan(z, info, heads, orders, periods, threads=8):
    set_num_threads(threads)
    blank = np.empty((0, 0), bool)
    if np.any(orders[:, -1] == 23):
        blank = np.zeros_like(z.eligible)
        blank[info.ri[:, 0], info.ri[:, 1]] = True
    size = len(heads) * len(orders)
    stats = np.empty((len(periods), size, len(account.FIELDS)), np.float32)
    pos = 0
    then = perf_counter()
    for seq, (rows, books) in enumerate(grid.blocks(z, info, heads)):
        stop = pos + len(rows) * len(orders)
        for k, (left, right) in enumerate(periods):
            stats[k, pos:stop] = account.batches(
                books, orders, z.daily, info.ri, info.paths, blank, left, right, SIDE
            )
        pos = stop
        if seq % 15 == 0:
            print(info.source, pos, size, round(perf_counter() - then, 2), flush=True)
    if pos != size or not np.isfinite(stats).all():
        raise ValueError("描述账户不完整")
    return stats


def read_stats(experiment, source, phase, fields=None):
    if phase in coverage.YEARS and experiment == "base":
        path = coverage.DEST / f"{source}_{phase}.parquet"
    else:
        path = HIST / f"{experiment}_{source}_{phase}.parquet"
    return pd.read_parquet(path, columns=fields)


def execute(z, info, heads, orders, experiment, years, threads):
    periods = [window(z.p, START, END)] + [
        window(z.p, max(START, f"{y}0101"), min(END, f"{y}1231")) for y in years
    ]
    values = scan(z, info, heads, orders, periods, threads)
    for phase, stats in zip(("full", *years), values, strict=True):
        d = pd.DataFrame(stats, columns=account.FIELDS)
        if phase != "full":
            d = d[list(coverage.KEEP)]
        d.to_parquet(HIST / f"{experiment}_{info.source}_{phase}.parquet", index=False)


def main(threads):
    read(OUT / "review.json")  # 仅在冻结结论已落盘后执行
    HIST.mkdir(parents=True, exist_ok=True)
    p = panel(END)
    z = features.prepare(p)
    safe = protected(z)
    heads, orders = grid.table(grid.STRUCTURE), grid.table(grid.COARSE)
    for source in POOLS:
        info = candidates.library(p, source)
        execute(z, info, heads, orders, "base", (2026,), threads)
        execute(safe, info, heads, orders, "safety", YEARS, threads)
        del info


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--threads", type=int, default=8)
    main(cli.parse_args().threads)

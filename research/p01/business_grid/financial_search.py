"""收入验证版同样执行有限网格与超大交叉。保留旧实验结果用于单独对照。"""

import argparse
import gc
import json

import pandas as pd

from . import events, design, search, audit, full_cross, fin_universe
from .settings import OUT, check, csv


def collect():
    rows = [json.loads(f.read_bytes()) for f in sorted(search.GRID.glob("*/done.json"))]
    rows = [i for i in rows if i["mode"] in (*search.MAIN_MODES, *fin_universe.CROSS)]
    totals = pd.DataFrame(rows)
    winners = pd.concat(
        [pd.read_csv(search.GRID / i["slug"] / "winners.csv") for i in rows]
    )
    csv("all_grid_totals.csv", totals)
    csv("all_grid_best.csv", winners)
    return totals, winners


def cpu(a):
    baseline = pd.read_csv(OUT / "fixed.csv").set_index("mode").loc["online"].to_dict()
    for book in search.BOOKS:
        events.with_book(a, book)
        for grid in ("strategy", "stock"):
            b, s = design.grid(grid)
            for mode in fin_universe.CROSS:
                if grid == "stock" and mode != "joint_fin":
                    continue
                if (search.GRID / f"{grid}_{book}_{mode}" / "done.json").exists():
                    continue
                search.one(a, mode, grid, b, s, baseline)
                collect()
                gc.collect()


def gpu(a):
    events.with_book(a, "base")
    dev = full_cross.Device()
    try:
        full_cross.process(a, dev, "joint_fin")
    finally:
        dev.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("fixed", "cpu", "gpu", "collect"))
    opt = ap.parse_args()
    check()
    if opt.mode == "collect":
        collect()
        return
    a = events.assets()
    if opt.mode == "fixed":
        events.with_book(a, "base")
        audit.fixed(a, tuple(fin_universe.MODES), "financial_fixed.csv")
    if opt.mode == "cpu":
        cpu(a)
    if opt.mode == "gpu":
        gpu(a)


if __name__ == "__main__":
    main()

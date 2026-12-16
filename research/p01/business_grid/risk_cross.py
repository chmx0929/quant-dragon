"""在现行风险排除提前生效的独立情景中，重做三类等预算个股与买卖参数搜索。"""

import argparse
from contextlib import contextmanager
import json
from unittest.mock import patch

import pandas as pd

from . import by_strategy as ds, champions, events, full_cross as fc, replay, risk_view
from . import search, summarize
from .attribution import CORE
from .settings import check, require


@contextmanager
def run_scope(scenario):
    risk_view.snapshot()
    cuts = pd.read_csv(risk_view.ROOT / "cuts.csv")
    selected = cuts.loc[cuts.scenario == scenario, "rid"].to_numpy()
    require(len(selected) > 0, "缺风险对照")
    root = risk_view.ROOT / scenario
    with (
        risk_view.restricted(selected),
        patch.object(search, "GRID", root),
        patch.object(ds, "LAYERS", root / "by_strategy"),
        patch.object(fc, "FOLDER", root / "temporary"),
        patch.object(champions, "ROOT", root / "evaluation"),
    ):
        yield root


def collect(root, modes):
    summary = []
    best = []
    for m in modes:
        folder = ds.LAYERS / m
        meta = json.loads((folder / "summary.json").read_bytes())
        verified = json.loads((folder / "verified.json").read_bytes())
        require(
            meta["version"] == verified["version"]
            and verified["mode"] == m
            and meta["stocks"] == len(fc.STOCKS),
            "风险网格未完成",
        )
        summary.append(
            dict(
                mode=m,
                stocks=meta["stocks"],
                total=meta["total"],
                evaluated=meta["evaluated"],
                checked=verified["coordinates"],
                **dict(zip(summarize.COUNTS, meta["counts"], strict=True)),
            )
        )
        best.append(pd.read_csv(folder / "verified.csv"))
    replay.persist(root, "cross_totals", pd.DataFrame(summary))
    replay.persist(root, "cross_best", pd.concat(best, ignore_index=True))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("task", choices=("search", "evaluate", "collect"))
    ap.add_argument("--scenario", choices=risk_view.SCENARIOS, default="announced")
    ap.add_argument("--modes", nargs="+", choices=CORE, default=CORE)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    check()
    with run_scope(args.scenario) as root:
        if args.task == "collect":
            collect(root, args.modes)
            return
        a = events.assets()
        events.with_book(a, "base")
        if args.task == "search":
            dev = ds.StrategyDevice()
            try:
                for mode in args.modes:
                    ds.process(a, dev, mode, args.limit)
                    summarize.extract(a, mode, bool(args.limit))
            finally:
                dev.close()
            if not args.limit:
                collect(root, args.modes)
        elif args.task == "evaluate":
            collect(root, args.modes)
            b, s = summarize.design.grid("strategy")
            for mode in args.modes:
                champions.inspect(a, mode, "cross", b, s)
            champions.combine("cross", args.modes)


if __name__ == "__main__":
    main()

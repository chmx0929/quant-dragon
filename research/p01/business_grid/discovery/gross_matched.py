"""零成本重跑 P01 全维参数与策略交叉，保持风险集一致。"""

import argparse
from contextlib import contextmanager
from functools import partial
from unittest.mock import patch
import pandas as pd
from .. import audit, summarize, kernel, full_cross as fc
from ..settings import require
from . import crossover, matched, gross
from .common import init


@contextmanager
def free():
    with (
        patch.object(matched, "ROOT", gross.DIR),
        patch.object(matched, "DIR", gross.DIR / "matched"),
        patch.object(crossover, "ROOT", gross.DIR),
        patch.object(crossover, "COST", 0.0),
        patch.object(audit, "trace", partial(audit.trace, cost=0.0)),
        patch.object(summarize, "evaluate", partial(summarize.evaluate, side=1.0)),
        patch.object(kernel, "compress", partial(kernel.compress, side=1.0)),
        patch.object(fc, "SIDE", 1.0),
    ):
        yield


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=("cpu", "gpu", "compare", "control"))
    cli.add_argument(
        "--modes",
        nargs="+",
        choices=crossover.MODES,
        default=["online", "priority", "strict"],
    )
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument(
        "--pool", default="all", choices=["all", "repaired", "pool", "repaired_pct"]
    )
    opt = cli.parse_args()
    init()
    opt.book = "base"
    with free():
        matched.run(opt)
    if opt.task == "cpu":
        for mode in opt.modes:
            folder = (
                gross.DIR / "matched" / opt.pool / "control" / ("strategy_base_" + mode)
            )
            df = pd.read_csv(folder / "winners.csv")
            require(df.equity.notna().all(), "缺少累计净值")


if __name__ == "__main__":
    main()

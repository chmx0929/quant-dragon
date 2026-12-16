"""每个测试年度单独训练，训练标签和交易回放全部按复权零费用计算。"""

import argparse
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
import gc

from . import actions, gross, lagged, learn, labels, machine, panel, predict, sweep
from .common import init


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--kind", choices=["mix", "learn"], default="mix")
    cli.add_argument("--pool", default="all")
    cli.add_argument(
        "--modes", nargs="+", default=["priority", "agree", "clear", "backed"]
    )
    cli.add_argument("--threads", type=int, default=4)
    opt = cli.parse_args()
    opt.objectives = tuple(machine.OBJECTIVES)
    opt.years = machine.YEARS
    init()
    a = panel.assets()
    book = actions.settle(a.p)
    mod = SimpleNamespace(__file__=__file__, quotes=lambda _: book, target=learn.actual)
    dest = gross.DIR / ("fit_" + opt.kind)
    raw = machine.label_frame

    def target(days, values, kind):
        y, w = raw(days, values, kind)
        if kind == "win":
            y = (values > 1e-10).astype(float)
        return y, w

    with (
        lagged.alternate(a) if opt.kind == "mix" else nullcontext(),
        patch.object(machine, "label_frame", target),
        patch.object(labels, "COST", 0.0),
        patch.object(learn, "COST", 0.0),
        patch.object(learn, "DIR", dest),
        patch.object(machine, "DIR", dest),
        patch.object(sweep, "ROOT", gross.DIR),
        patch.object(machine, "labels", mod),
    ):
        for mode in opt.modes:
            learn.compare(a, book, mode, opt.pool)
            machine.run(a, mode, opt.pool, opt)
            gc.collect()
            predict.create(a, mode, opt.pool, opt.kind)


if __name__ == "__main__":
    main()

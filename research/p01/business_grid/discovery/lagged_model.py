"""对独立重建的历史归属重新逐年扩窗，保留与初版模型一致的学习超参数。"""

from unittest.mock import patch
from types import SimpleNamespace
import argparse
import gc

from . import actions, panel, lagged, learn, machine, predict
from .common import ROOT, init

DIR = ROOT / "learn_lagged"


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--modes",
        nargs="+",
        default=["priority", "agree"],
        choices=["priority", "agree", "backed", "clear"],
    )
    cli.add_argument("--pool", default="all")
    cli.add_argument("--threads", type=int, default=3)
    opt = cli.parse_args()
    opt.objectives = tuple(machine.OBJECTIVES)
    opt.years = machine.YEARS
    init()
    a = panel.assets()
    book = actions.settle(a.p)
    mod = SimpleNamespace(
        __file__=learn.__file__, quotes=lambda _: book, target=learn.actual
    )
    with (
        lagged.alternate(a),
        patch.object(learn, "DIR", DIR),
        patch.object(machine, "DIR", DIR),
        patch.object(machine, "labels", mod),
    ):
        for mode in opt.modes:
            learn.compare(a, book, mode, opt.pool)
            machine.run(a, mode, opt.pool, opt)
            gc.collect()
            predict.create(a, mode, opt.pool, "mix")


if __name__ == "__main__":
    main()

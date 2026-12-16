"""个股及同伴资金流在 t-1 截止的模型对照。同时比较 2021 冻结和按年更新。"""

import argparse
import gc
from unittest.mock import patch

import numpy as np

from . import extended_ml as ml, flow, gross, panel, prior_features as pf
from .common import init
from ..settings import require

ORIGINAL = ml.expanded
BASE = ml.extract
FIELDS = ["mf_" + x for x in flow.FLOW]


def features(a, z):
    original = ORIGINAL(a, z)
    left = original.shape[1] - len(ml.CONTEXT)
    values = z[flow.FLOW].to_numpy(np.float32)
    require(not np.isinf(values).any(), "资金指标非有限值")
    return np.column_stack([original[:, :left], values, original[:, left:]])


def extract(a, mode, early):
    with flow.attach(early):
        return BASE(a, mode, early)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--modes", nargs="+", default=["priority", "backed", "agree", "clear"]
    )
    parser.add_argument("--threads", type=int, default=5)
    parser.add_argument("--verify", action="store_true")
    opt = parser.parse_args()
    init()
    root = gross.DIR / "funds"
    with (
        patch.object(ml, "ADDED", ml.ADDED + FIELDS),
        patch.object(ml, "extract", extract),
        patch.object(ml, "expanded", features),
        patch.object(gross, "DIR", root),
    ):
        if opt.verify:
            from . import refit

            for mode in opt.modes:
                refit.run(mode, opt.threads)
                gc.collect()
        else:
            past = pf.assets()
            current = panel.assets()
            for mode in opt.modes:
                ml.fit(past, current, mode, opt.threads)
                gc.collect()


if __name__ == "__main__":
    main()

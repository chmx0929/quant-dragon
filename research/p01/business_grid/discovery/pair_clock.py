"""改变年初允许提出第一张委托的时间，保持买卖与选择标准不变。"""

import sys
from unittest.mock import patch
import numpy as np
from . import pair_cross as pc, pair_select as ps
from .common import dump, digest

DIR = pc.DIR / "aligned"
BASE = pc.period


def aligned(z, sample):
    start, stop = BASE(z, sample)
    return np.maximum(0, start - 1), stop


def main():
    with (
        patch.object(pc, "period", aligned),
        patch.object(pc, "DIR", DIR),
        patch.object(ps, "DIR", DIR / "selection"),
        patch.object(sys, "argv", ["pair_clock"]),
    ):
        pc.main()
        ps.main()
        dump(
            DIR / "audit.json",
            dict(source=digest(__file__), checks=digest(ps.DIR / "audit.json")),
        )


if __name__ == "__main__":
    main()

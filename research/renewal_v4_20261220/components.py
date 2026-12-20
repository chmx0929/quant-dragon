"""冻结续持后逐块单独全交叉。用来识别有经济意义的维度和纯粹的数字尖峰。"""

from __future__ import annotations

from itertools import product

import numpy as np

from research.rotation_v4_20261220 import credible

from . import decisions, inputs, screen, training
from . import rules as r

S, W = screen.S, screen.W


def anchors():
    z = screen.read("duration")
    d = screen.read("broad")

    def best(k, z=z, fam="fast"):
        return r.parse(screen.top(z, k, 1, fam)[r.COLUMNS].iloc[0])

    return {
        **r.OFF,
        "Train": training.load()["R_pressure"],
        "D": best("score"),
        "D6": best("stable"),
        "Dr": best("reg_gain"),
        "Da": best("auc_gain"),
        "Dq": best("efficiency"),
        "Simple": best("simple", d, "plain"),
        "Wide": best("score", d, ""),
        "Clean": best("clean", d, ""),
    }


def design():
    yield (
        "bids",
        [1, 2, S + 1, S + 2],
        np.array(
            list(
                product(
                    range(0, 131, 10),
                    range(0, 101, 10),
                    range(0, 131, 10),
                    range(0, 101, 10),
                )
            )
        ),
    )
    quotes = [(0, 0)] + list(
        product([10, 20, 25, 30, 40, 50, 60, 75, 90, 100, 125], range(1, 5))
    )
    yield (
        "asks",
        [6, 7, S + 6, S + 7],
        np.array([(*i, *j) for i in quotes for j in quotes]),
    )
    yield (
        "life",
        [3, 4, 5, S + 3, S + 4, S + 5],
        np.array(
            list(
                product(
                    range(2, 8),
                    range(1, 7),
                    range(5),
                    range(5, 12),
                    range(2, 8),
                    range(5),
                )
            )
        ),
    )
    yield (
        "stages",
        [S + 3, S + 19, S + 20, S + 21, S + 22, S + 23],
        np.array(
            [
                (h, c, u, v, k, m)
                for h, c, u, v, k, m in product(
                    range(5, 11),
                    [15, 25, 33, 40, 50, 60, 67, 75, 85],
                    range(2, 7),
                    range(3, 9),
                    range(1, 6),
                    range(1, 7),
                )
                if u < h and k < v < h
            ]
        ),
    )
    protect = [(0, 0, 0)] + list(
        product([75, 100, 125, 150, 200, 250, 300], [0, 25, 50, 100], [-20, 0, 20, 101])
    )
    stops = [0, 75, 100, 150, 200]
    for j, b in enumerate([0, S]):
        yield (
            f"guard{j}",
            [b + 16, b + 17, b + 18, b + 24],
            np.array([(*u, k) for u, k in product(protect, stops)]),
        )
    yield (
        "sizes",
        [0, 25, S, S + 25],
        np.array(
            list(
                product(
                    range(7),
                    [50, 65, 80, 90, 100, 110, 125],
                    range(7),
                    [50, 65, 80, 90, 100, 110, 125],
                )
            )
        ),
    )
    cond = [(0, 0)] + list(
        product([-50, -30, -20, -10, 10, 20, 30, 50, 75], range(1, 8))
    )
    yield (
        "cond",
        [26, 27, S + 26, S + 27],
        np.array([(*i, *j) for i in cond for j in cond]),
    )
    yield (
        "money",
        list(range(W, W + 7)),
        np.array(
            [
                (n, p, w, market, 0, c, 0)
                for n, p, w, market, c in product(
                    range(1, 23),
                    [0, 10, 15, 20, 25, 30, 35, 40, 45],
                    [0, 10, 20, 30, 40, 50, 60, 80],
                    range(1, 11),
                    [35, 45, 50, 55, 65],
                )
            ]
        ),
    )
    yield (
        "flow",
        list(range(W, W + 7)),
        np.array(
            [
                (n, p, w, market, k, 50, b)
                for n, p, w, market, k, b in product(
                    (4, 10, 21, 22),
                    [-45, -25, 20, 35, 45],
                    [0, 20, 40, 80],
                    range(1, 11),
                    range(10),
                    [-20, 0, 20],
                )
            ]
        ),
    )


def blocks():
    bases = anchors()
    for key, j, vals in design():
        for tag, p in bases.items():
            x = np.tile(r.vector(p), (len(vals), 1))
            x[:, j] = vals
            yield f"{key}_{tag}", x


def run(data):
    inputs.check()
    src = decisions.prepare(credible.strict(data))
    return screen.analyze(src, blocks(), keep=12, note=11)

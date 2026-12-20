"""离散空间覆盖。分开大范围、原型附近、两侧都续、轻参数。映射在每次运行时保持不变。"""

from __future__ import annotations

import numpy as np
from scipy.stats import qmc

from research.rotation_v4_20261220 import credible

from . import decisions, inputs, screen
from . import rules as r

SEED = 202612206
FAMILIES = ("broad", "near", "two", "plain")
DRAWS = 20
BLOCK = 16


def draw(u, kind):
    Z = np.tile(r.vector(r.C35), (len(u), 1))

    def setcol(j, bins):
        if isinstance(bins, int):
            Z[:, j] = bins
        else:
            Z[:, j] = np.asarray(bins)[(u[:, j] * len(bins)).astype(int)]

    wide = kind == "broad"
    plain = kind == "plain"
    two = kind == "two"
    for j, b in enumerate((0, screen.S)):

        def pick(k, v):
            setcol(b + k, v)

        if wide:
            pick(
                0, [0, 0, 0, 1, 2, 3, 4, 5, 6] if not j else [1, 1, 1, 0, 2, 3, 4, 5, 6]
            )
        elif not plain:
            pick(0, [j] * 5 + [1 - j, 2, 4])
        pick(1, range(0, 161, 10) if wide else [30, 40, 45, 50, 50, 55, 60, 70, 80, 90])
        pick(2, range(0, 121, 10) if wide else [0, 5, 10, 15, 20, 25, 30, 40, 50])
        pick(
            3,
            (range(5, 13) if j else range(2, 8))
            if wide
            else ([6, 7, 7, 8, 9] if j else [3, 4, 4, 4, 5]),
        )
        pick(4, range(1, 8) if wide else ([3, 4, 4, 5, 6] if j else [2, 3, 3, 4, 5]))
        pick(5, range(0, 7) if wide else [1, 2, 2, 2, 3, 4])
        pick(6, range(0, 121, 10) if wide else [0, 10, 20, 25, 30, 40, 50, 60, 75])
        pick(7, [1, 2, 3, 4] if wide else [1, 2, 2, 3])
        if not (plain and j):
            styles = list(range(1, 10)) if not plain else [1, 1, 2, 3]
            if j and not two:
                styles = [0] * (9 if wide else 27) + styles
            pick(8, styles)
            pick(9, range(1, 13) if wide else [1, 3, 4, 5, 7, 7, 8, 9, 10, 11, 12])
            pick(10, range(1, 11) if wide else [1, 2, 5, 5, 5, 6, 7, 8, 9, 10])
            pick(
                11, range(-40, 71, 10) if wide else [-20, -10, 0, 0, 10, 15, 20, 30, 40]
            )
            pick(
                12,
                range(-60, 41, 10) if wide else [-40, -30, -20, -10, -10, 0, 0, 10, 20],
            )
            pick(13, range(1, 10) if wide else [1, 2, 3, 4, 4, 5, 6])
            pick(14, [5, 10, 15, 20, 25, 30, 40, 50] if not plain else 20)
            pick(15, [0, 1, 2, 2, 2] if not plain else 2)
            pick(16, [0, 0, 0, 100, 150, 200, 250, 300] if not plain else [0, 200])
            if not plain:
                pick(17, [0, 0, 0, 25, 50, 75, 100, 150])
                pick(18, [-25, 0, 0, 0, 25, 101])
                pick(28, [-1, -1, -1, 0, 1, 2, 3, 4, 5, 6])
        if j:
            pick(
                19,
                [15, 25, 33, 40, 50, 60, 67, 75, 85]
                if wide
                else [25, 33, 50, 50, 67, 75],
            )
            pick(20, [2, 3, 4, 5, 6] if wide else [3, 4, 4, 5])
            pick(21, [4, 5, 6, 7, 8] if wide else [4, 5, 5, 6])
            pick(22, [1, 2, 3, 4, 5] if not plain else 3)
            pick(23, [1, 1, 1, 2, 3, 4, 5, 6] if not plain else [1, 1, 2, 3])
            Z[:, b + 20] = np.minimum(Z[:, b + 20], Z[:, b + 3] - 1)
            Z[:, b + 21] = np.minimum(Z[:, b + 21], Z[:, b + 3] - 1)
            Z[:, b + 22] = np.minimum(Z[:, b + 22], Z[:, b + 21] - 1)
        if not plain:
            pick(24, [0, 0, 0, 0, 0, 75, 100, 125, 150, 200])
            pick(
                25,
                [60, 75, 90, 100, 100, 100, 110, 125]
                if wide
                else [90, 100, 100, 100, 100, 110],
            )
            pick(26, [-40, -20, -10, 10, 20, 40, 60, 80])
            pick(27, [0] * (6 if wide else 12) + list(range(1, 8)))
            Z[Z[:, b + 27] == 0, b + 26] = 0
        # 纯记账简化。没有续期的份额不因多余的样本点改变触发。
        Z[Z[:, b + 8] == 0, b + 13] = 0
        Z[Z[:, b + 8] == 0, b + 28] = -1
    g = screen.W
    setcol(
        g, range(1, 23) if wide else [4, 5, 8, 9, 10, 10, 10, 11, 12, 15, 20, 21, 22]
    )
    setcol(
        g + 1,
        [-45, -30, -15, 0, 10, 15, 20, 25, 30, 35, 40, 45]
        if wide
        else [15, 20, 25, 30, 35, 35, 40, 45, 45],
    )
    setcol(g + 2, [0, 5, 10, 20, 30, 40, 50, 60, 80, 100])
    if not plain:
        setcol(g + 3, range(1, 11) if wide else [1, 1, 1, 2, 5, 6, 7, 8, 9, 10])
        setcol(g + 4, range(10) if wide else [0] * 10 + [1, 2, 3, 4, 5, 6, 7, 8, 9])
        setcol(
            g + 5, range(20, 81, 5) if wide else [35, 40, 45, 50, 50, 50, 55, 60, 65]
        )
        setcol(g + 6, [-30, -20, -10, 0, 0, 0, 10, 20, 30])
    return Z


def blocks(d=DRAWS, b=BLOCK):
    for j, kind in enumerate(FAMILIES):
        rng = qmc.Sobol(d=r.DIM, scramble=True, seed=SEED + j)
        for k in range(2 ** (d - b)):
            yield f"{kind}_{k:02}", draw(rng.random(2**b), kind)


def run(data):
    inputs.check()
    src = decisions.prepare(credible.strict(data))
    return screen.analyze(src, blocks(), keep=26, note=4)

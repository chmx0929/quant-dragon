"""分数只用于区间内相对排序，年化使用与旧账相同的 242 日。"""

import numpy as np

from . import account as a
from .inputs import DIRECT, FIRST


def value(x, days):
    gain, dd, win, n, sr = x[:, :5].T
    return (
        np.log1p(gain) * 242 / days
        + 0.8 * ((np.rint(n * win) + 5) / (n + 10) - 0.5)
        + 0.15 * sr
        - 1.5 * dd
    )


def points(x, y):
    return 0.4 * value(x, 887) + 0.6 * value(y, 456)


def duo(src, A, mode="matched"):
    assert (
        len(src.days) - src.lo(FIRST) == 887 and len(src.days) - src.lo(DIRECT) == 456
    )
    return (a.many(src, A, FIRST, mode), a.many(src, A, DIRECT, mode))


def describe(x, prefix=""):
    return {prefix + f: v for f, v in zip(a.NAMES, x, strict=False)}


def pair(x, y):
    return dict(
        **describe(x, "reg_"),
        **describe(y, "auc_"),
        score=points(x[None, :], y[None, :])[0],
    )

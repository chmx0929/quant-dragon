"""相同时间段内平衡三项结果，任一单项落后均不直接淘汰。"""

import numpy as np
from numba import njit

CHOICES = ("combined", "gain_first", "win_first", "safer")


@njit(cache=True, inline="always")
def scores(equity, n, w, dd):
    if equity <= 0 or n <= 0:
        return -1e8, -1e8, -1e8, -1e8
    g = np.log2(equity)
    v = (w - 0.5 * n) * 10.0 / (n + 20.0)
    d = 10.0 * dd
    joint = g + v - d
    return joint, joint + g, joint + v, joint - d


def frame(data, prefix="", adjust=True):
    eq, n, w, dd = [
        data[prefix + k].to_numpy(float) for k in ("equity", "n", "w", "dd")
    ]
    g = np.log2(np.maximum(1.0e-150, eq))
    h = 10.0 * (w - 0.5 * n) / np.maximum(1, n + (20.0 if adjust else 0.0))
    risk = 10.0 * dd
    raw = g + h - risk
    out = np.column_stack([raw, raw + g, raw + h, raw - risk])
    out[(n <= 0) | (eq <= 0) | (~np.isfinite(raw))] = -1e8
    return out


def annotate(data, prefix=""):
    data = data.copy()
    values = frame(data, prefix)
    for index, col in enumerate(CHOICES):
        data[prefix + col] = values[:, index]
    data[prefix + "unadjusted"] = frame(data, prefix, False)[:, 0]
    return data

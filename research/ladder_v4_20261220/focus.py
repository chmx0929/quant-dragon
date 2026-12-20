"""已知全样本后挑出的 K、Q、D，平滑对照 P；只作事后剖析。"""

from __future__ import annotations
from itertools import product
import numpy as np
from research.auction_v4_20261219.combine import heat_flags
from .signals import S, B

TARGETS = {
    B: ("original", "none", 100, 3, 120, 70),
    S: ("original", "legacy", 50, 3, 120, 70),
    "C": ("strength", "none", 100, 3, 120, 70),
    "K": ("strength", "fail", 0, 20, 240, 70),
    "Q": ("strength", "vote_weak", 25, 10, 120, 80),
    "D": ("strength", "fail", 50, 20, 240, 80),
    "P": ("strength", "blend", 50, 3, 120, 70),
}


def series(u, name, lag=0, alternate=None):
    gate, cond, keep, w, h, c = TARGETS[name]
    if cond == "legacy":
        f = heat_flags(u.a)[1]
    elif cond == "blend":
        f = np.mean(
            [
                u.flags(k, t, ref, level)
                for k, t, ref, level in product(
                    ("fail", "vote_weak"), (10, 15, 20), (120, 180, 240), (70, 75, 80)
                )
            ],
            axis=0,
        )
    else:
        f = u.flags(cond, w, h, c)
    if alternate is not None:
        f = alternate
    if lag:
        assert lag > 0
        f = np.r_[np.zeros(lag, f.dtype), f[:-lag]]
    return f


def candidate(u, name, gate=None, lag=0, custom=None):
    default, _, keep, *_ = TARGETS[name]
    return u.make(gate or default, keep=keep, custom=series(u, name, lag, custom))

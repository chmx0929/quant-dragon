"""锁定后误差检验。共用报价和时间偏移，再看调拨、波幅和强弱条件自己的邻域。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
from scipy.stats import qmc

from research.rotation_v4_20261220 import (
    engine as old,
)
from research.rotation_v4_20261220 import (
    neighbors as prev,
)
from research.rotation_v4_20261220 import (
    rules as previous,
)

from . import account as e
from . import ballot, catalog, inputs
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST

S = len(r.FAST)
TRIALS = 4096
COLUMNS = ["gain", "win", "dd", "sharpe", "n", "vol", "top1", "top3"]


def keypoints():
    u = prev.perturbations()[0]
    assert len(u) == TRIALS
    for mask in ("quotes", "times", "joint"):
        q = u.copy()
        for j, (_, k, col, _) in enumerate(prev.AXES):
            if col in ("edge", "hurdle", "weak", "bid_adj") or (
                k != mask and mask != "joint"
            ):
                q[:, j] = 0
        yield mask, q


def jitter(p, q):
    a = np.tile(r.vector(p), (len(q), 1))
    mapping = dict(strong="h", surround="m")
    for j, (side, _, col, _) in enumerate(prev.AXES):
        if not q[:, j].any():
            continue
        ix = S * side + r.Side._fields.index(mapping.get(col, col))
        a[:, ix] += q[:, j]
        if col in ("br", "lift", "lead"):
            a[:, ix] = np.maximum(a[:, ix], 0)
    return a


def roll(data, tag, p, b, q):
    if tag not in inputs.OLD:
        return e.many(data, jitter(p, q), b)[:, : e.NSTAT]
    left, right, w, index = previous.book(data.t, p)
    assert (left == left[0]).all() and (right == right[0]).all()
    models = prev.alternatives(np.array([left[0], right[0]]), q)
    return prev.kernel(
        data.t,
        data.feed[1:],
        w,
        index,
        models,
        data.lo(b),
        *old.mode_arg("matched"),
        old.faults(data.t),
    )


def record(out, y, ref, **kwargs):
    for j, k in enumerate(e.FIELDS):
        if k not in COLUMNS:
            continue
        x = y[:, j] if ref is None else y[:, j] - ref[:, j]
        lo, q25, med, q75, hi = np.quantile(x, [0.05, 0.25, 0.50, 0.75, 0.95])
        out.append(
            dict(
                **kwargs,
                metric=k,
                n=len(x),
                p05=lo,
                q25=q25,
                median=med,
                q75=q75,
                p95=hi,
                up=(x > 1.0e-10).mean(),
                down=(x < -1.0e-10).mean(),
                tie=(abs(x) <= 1.0e-10).mean(),
            )
        )


def alter(src, amount):
    m = src.feed.m.copy()
    # 整体移动历史分数的压力，7 由已移位的 5 再做三日均值。
    m[:, 1:4] = np.clip(m[:, 1:4] + amount * 0.01, -1.0, 1.0)
    m[:, 5:] = np.clip(m[:, 5:] + amount * 0.01, -1.0, 1.0)
    m[:, 7] = pd.Series(m[:, 5]).rolling(3, min_periods=1).mean()
    return replace(src, feed=src.feed._replace(m=np.ascontiguousarray(m)))


def run(data):
    inputs.check()
    src = c.strict(data)
    oldplans = c.base(data)
    fixed = {k: p for k, p in catalog.read().items() if not isinstance(p, dict)}
    mix = {k: oldplans[k] for k in ("J", "L35", "L45_U")}
    mix.update(fixed)
    out = c.collection()
    for b in (FIRST, DIRECT):
        constants = {
            k: c.stats(src, k, p, b).to_numpy()[None, :] for k, p in mix.items()
        }
        for label, q in keypoints():
            results = {k: roll(src, k, p, b, q) for k, p in mix.items()}
            for k, y in results.items():
                record(out["jitter"], y, None, tag=k, start=b, base="raw", case=label)
                for base in ("L45_U", "L35", "J"):
                    if k == base:
                        continue
                    record(
                        out["jitter"],
                        y,
                        results[base],
                        tag=k,
                        start=b,
                        base=base,
                        case=label,
                    )
                    record(
                        out["jitter"],
                        y,
                        constants[base],
                        tag=k,
                        start=b,
                        base=base + "_fixed",
                        case=label,
                    )
        for label, wide in (("small", False), ("large", True)):
            choices = qmc.Sobol(r.DIM, seed=77411 + int(wide)).random_base2(12)
            for k, p in fixed.items():
                X = ballot.tests(r.vector(p)[None, :], choices, wide)
                v = e.many(src, X, b)
                record(out["jitter"], v, None, tag=k, start=b, base="raw", case=label)
                for base in ("L45_U", "L35", "J"):
                    record(
                        out["jitter"],
                        v,
                        constants[base],
                        tag=k,
                        start=b,
                        base=base + "_fixed",
                        case=label,
                    )
    for delta in (-10, -5, -2, -1, 0, 1, 2, 5, 10):
        temp = alter(src, delta) if delta else src
        for k, p in {**c.base(temp), **fixed}.items():
            for b in (FIRST, DIRECT):
                s = c.stats(temp, k, p, b)
                out["markets"].append(dict(tag=k, shift=delta, start=b, **s.to_dict()))
    return c.join(out)

"""把锁定后大扰动分为七组。在完全相同的 4096 套扰动中遍历所有开关组合，分摊交互损失。"""

from __future__ import annotations

from math import factorial

import numpy as np
from scipy.stats import qmc

from . import account as a
from . import ballot, inputs, pair, probe, secondary, storage
from . import common as c
from . import rules as r

S = len(r.FAST)
GROUPS = {
    "quotes": [s + i for s in (0, S) for i in (1, 2, 6)],
    "clock": [s + i for s in (0, S) for i in (3, 4)],
    "renew": [s + i for s in (0, S) for i in (11, 12, 13, 14)] + [16],
    "trail": [s + i for s in (0, S) for i in (5, 7)],
    "stage": [S + i for i in (19, 20, 21, 22)],
    "size": [25, S + 25],
    "fund": [2 * S + k for k in (0, 1, 2, 5, 6)],
}


def variables(tag, x, base, ref, src, b, out):
    for i in range(r.DIM):
        values = np.unique(x[0, :, i])
        if len(values) == 1:
            continue
        group = next(k for k, v in GROUPS.items() if i in v)
        # 阶段时钟联动时，单独改回看不能超过第二份最早日。
        move = np.unique(x[:, :, i].T, axis=0)
        z = np.repeat(base[:, None, :], len(move), axis=1)
        z[:, :, i] = move.T
        z[:, :, S + 22] = np.minimum(z[:, :, S + 22], z[:, :, S + 21] - 1)
        y = secondary.batch(src, probe.stack(*z), b)
        for t, q in zip(move, y, strict=True):
            out["axis"].append(
                dict(
                    tag=tag,
                    start=b,
                    group=group,
                    variable=r.COLUMNS[i],
                    lead=t[0],
                    brk=t[1],
                    gain=q[0],
                    dd=q[1],
                    win=q[2],
                    sharpe=q[4],
                    above=q[0] > ref + 1.0e-10,
                )
            )
        out["span"].append(
            dict(
                tag=tag,
                start=b,
                group=group,
                variable=r.COLUMNS[i],
                level_count=len(y),
                min_gain=y[:, 0].min(),
                median_gain=np.median(y[:, 0]),
                max_gain=y[:, 0].max(),
                worst_dd=y[:, 1].max(),
                above=(y[:, 0] > ref + 1.0e-10).mean(),
            )
        )


def explain(src, tag, branches, out, verify):
    x = np.array([r.vector(p) for p in branches])
    noise = qmc.Sobol(r.DIM, seed=77412).random_base2(12)
    alt = np.stack([ballot.tests(q[None, :], noise, True) for q in x])
    n = len(GROUPS)
    needed = set(np.flatnonzero((alt != x[:, None, :]).any(axis=(0, 1))))
    cols = sum(GROUPS.values(), [])
    assert len(cols) == len(set(cols)) and set(cols) == needed
    for b in (inputs.FIRST, inputs.DIRECT):
        old = c.stats(src, "L45_U", c.base(src)["L45_U"], b).gain
        original = a.run(src, pair.read(src)[tag], b)[0]
        remaining = np.log1p(original.gain) - np.log1p(old)
        variables(tag, alt, x, old, src, b, out)
        log = np.empty((2**n, len(noise)))
        dd = np.empty_like(log)
        for mask in range(2**n):
            idx = sum(
                [
                    columns
                    for j, columns in enumerate(GROUPS.values())
                    if mask & (1 << j)
                ],
                [],
            )
            p = np.repeat(x[:, None, :], len(noise), axis=1)
            p[:, :, idx] = alt[:, :, idx]
            y = secondary.batch(src, probe.stack(*p), b)
            log[mask] = np.log1p(y[:, 0])
            dd[mask] = y[:, 1]
            out["coalition"].append(
                dict(
                    tag=tag,
                    start=b,
                    mask=mask,
                    fields=" ".join(k for j, k in enumerate(GROUPS) if mask & (1 << j)),
                    avg=log[mask].mean(),
                    gain=np.median(y[:, 0]),
                    dd=np.median(y[:, 1]),
                    sharpe=np.median(y[:, 4]),
                    above=(y[:, 0] > old + 1.0e-10).mean(),
                )
            )
        np.testing.assert_allclose(log[0], np.log1p(original.gain), atol=1.0e-10)
        d = verify[
            (verify.tag == tag)
            & (verify.start == b)
            & (verify.metric == "gain")
            & (verify["case"] == "large")
            & (verify.base == "L45_U_fixed")
        ].iloc[0]
        assert abs(d.up - (np.expm1(log[-1]) > old + 1.0e-10).mean()) < 1.0e-10
        assert abs(np.median(np.expm1(log[-1])) - old - d["median"]) < 1.0e-8
        total = np.zeros_like(log[0])
        for j, key in enumerate(GROUPS):
            value = np.zeros_like(log[0])
            water = np.zeros_like(log[0])
            k = 1 << j
            for i in range(2**n):
                if i & k:
                    continue
                bits = i.bit_count()
                weight = factorial(bits) * factorial(n - 1 - bits) / factorial(n)
                value += weight * (log[i | k] - log[i])
                water += weight * (dd[i | k] - dd[i])
            total += value
            out["share"].append(
                dict(
                    tag=tag,
                    start=b,
                    item=key,
                    credit=remaining,
                    mean=value.mean(),
                    dd=water.mean(),
                    mean_loss=(log[0] - log[-1]).mean(),
                    fraction=value.mean() / (log[-1] - log[0]).mean(),
                    alone=np.median(np.expm1(log[k])),
                    alone_above=(np.expm1(log[k]) > old + 1.0e-10).mean(),
                    keep=np.median(np.expm1(log[-1 - k])),
                    keep_above=(np.expm1(log[-1 - k]) > old + 1.0e-10).mean(),
                )
            )
        np.testing.assert_allclose(total, log[-1] - log[0], atol=1.0e-9, rtol=0)
        print("七项分解", tag, b, flush=True)


def run(data):
    inputs.check()
    src = c.strict(data)
    bag = c.collection()
    verify = storage.get("probe", "jitter")
    for k, branches in pair.components().items():
        explain(src, k, branches, bag, verify)
    return c.join(bag)

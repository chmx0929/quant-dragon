"""同日漏单在首个实际穿价分钟不利界内重新估价。只在当天匹配已存在的委托。"""

from __future__ import annotations

from collections import namedtuple

import numpy as np
from numba import njit, prange

from research.rotation_v4_20261220 import engine as old
from research.rotation_v4_20261220 import rules as orig
from research.rotation_v4_20261220.inputs import Feed, Tape

from . import account as a
from . import bounds, catalog, inputs, omission, pair, resample, storage
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST

Trace = namedtuple("Trace", [*Tape._fields, "slots", "minutes"])
TAGS = (*inputs.OLD, "M40", "M45", "P45", "GH40", "GH45")


def extended(src, raw):
    ids = {code: i for i, code in enumerate(src.names)}
    slots = np.zeros(src.t.bars.shape[:2], np.int32)
    size = max(len(z) for z in raw.values())
    prices = np.zeros((len(raw) + 1, size, 2), np.int32)
    for j, (k, v) in enumerate(raw.items(), 1):
        s, day = k.rsplit("_", 1)
        slots[src.lo(int(day)), ids[s]] = j
        prices[j, : len(v)] = v[:, 2:4]
    return Trace(*src.t, slots, prices)


@njit
def clip(t, i, c, mode, buy, bp, fail, restriction):
    q, x = old.match(t, i, c, 0, buy, bp, fail, restriction)
    if x <= 0 or (mode == 1 and t.day[i] < DIRECT):
        return q, x
    op = t.bars[i, c, 1]
    if t.bars[i, c, 12] and (op < q if buy else op > q):
        return q, x
    j = t.slots[i, c]
    if not j:
        return q, 0
    for z in t.minutes[j]:
        hi = z[0]
        lo = z[1]
        if not hi:
            break
        if buy and lo < q:
            return q, min(q, hi)
        if not buy and hi > q:
            return q, max(q, lo)
    return q, 0


def compile_kernel(model):
    # 两代账户复用各自的交易函数体，仅局部提交自定义撮合，不触碰原函数或全局模块。
    solve = njit(bounds.local(model.trade.py_func, match=clip))

    @njit(parallel=True)
    def test(t, u, arms, weights, idx, lo, mode, base, cases, n, save):
        m = len(t.day)
        z = np.empty((len(cases), n))
        returns = np.empty((len(cases), m - lo if save else 0))
        blank2 = np.empty((0, 0))
        blank3 = np.empty((0, 0, 0))
        for k in prange(len(cases)):
            changes = base.copy()
            for day in cases[k]:
                if day >= 0:
                    changes[day, 0] = -1
            solve(
                Feed(t, u[0], u[1], u[2], u[3], u[4]),
                arms,
                weights,
                idx,
                lo,
                m,
                mode,
                0,
                changes,
                z[k],
                blank2,
                blank3,
                blank3,
                returns[k],
            )
        return z, returns

    return test


def args(t, k, p):
    if k in inputs.OLD:
        left, right, weights, index = orig.book(t, p)
        return np.stack([left, right], axis=1), weights, index
    matrix, index = r.book(t, p)
    return *a.split(matrix), index


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    truth = storage.get("bounds", "summary")
    t = extended(src, raw)
    plans = {**c.base(src), **catalog.read(), **pair.read(src)}
    kernels = {False: compile_kernel(old), True: compile_kernel(a)}
    out = c.collection()
    for b in (DIRECT, FIRST):
        days = omission.cards(src, b)
        for label, mode in [("all", 0)] if b == DIRECT else [("all", 0), ("post", 1)]:

            def run_cases(k, cases, record=False):
                calc = kernels[k not in inputs.OLD]
                return calc(
                    t,
                    src.feed[1:],
                    *args(src.t, k, plans[k]),
                    src.lo(b),
                    mode,
                    a.faults(src.t),
                    cases,
                    a.NSTAT,
                    record,
                )

            values = {}
            series = []
            for k in TAGS:
                x, h = run_cases(k, np.full((1, 1), -1, dtype=np.int32), True)
                base = truth[
                    (truth.tag == k) & (truth.start == b) & (truth.bound == label)
                ].iloc[0]
                np.testing.assert_allclose(
                    x[0, :5],
                    [base.gain, base.dd, base.win, base.n, base.sharpe],
                    rtol=0,
                    atol=1.0e-8,
                )
                series.append(h[0])
                values[k] = x[0, 0]
            ret = np.stack(series)
            n = ret.shape[1]
            zero = np.zeros_like(ret)
            for w in (10, 20, 40):
                z = resample.calc(
                    np.arange(n + 1, dtype=np.int32),
                    resample.blocks(n, w, b),
                    ret,
                    zero,
                    zero,
                )
                j = TAGS.index("L45_U")
                for i, k in enumerate(TAGS):
                    if k in inputs.OLD:
                        continue
                    delta = z[i, :, 0] - z[j, :, 0]
                    left, right = np.quantile(delta, [0.025, 0.975])
                    out["blocks"].append(
                        dict(
                            tag=k,
                            start=b,
                            bound=label,
                            block=w,
                            low=left,
                            high=right,
                            above=(delta > 0).mean(),
                        )
                    )
            for degree in (1, 2, 3):
                cases = np.ascontiguousarray(omission.rows(days, degree)[:, :, 0])
                # 只需共同比较基准与当前无换股代表，按块重放，内存独立于组合总数。
                for k in ("L45_U", "M40", "M45", "P45", "GH40", "GH45"):
                    z = np.vstack(
                        [
                            run_cases(k, cases[i : i + 32768])[0][:, :5]
                            for i in range(0, len(cases), 32768)
                        ]
                    )
                    assert np.isfinite(z).all()
                    if k == "L45_U":
                        ref = z
                    x = z[:, 0]
                    gap = x - ref[:, 0]
                    j = gap.argmin()
                    effect = (abs(x - values[k]) > 1.0e-9) | (
                        abs(ref[:, 0] - values["L45_U"]) > 1.0e-9
                    )
                    out["missing"].append(
                        dict(
                            tag=k,
                            start=b,
                            bound=label,
                            degree=degree,
                            cases=len(z),
                            base=values[k],
                            low=x.min(),
                            maxdd=z[:, 1].max(),
                            changed=effect.sum(),
                            above=(gap > 1.0e-9).mean(),
                            changed_above=(gap[effect] > 1.0e-9).mean(),
                            behind=(gap < -1.0e-9).sum(),
                            low_gap=gap[j],
                            own=x[j],
                            ref=ref[j, 0],
                            at=" ".join(map(str, src.days[cases[j]])),
                        )
                    )
                    if degree == 1:
                        for i, day in enumerate(cases[:, 0]):
                            out["singles"].append(
                                dict(
                                    tag=k,
                                    start=b,
                                    bound=label,
                                    buy=src.days[day],
                                    symbol=src.names[src.t.code[day - 1]],
                                    gain=x[i],
                                    dd=z[i, 1],
                                    gap=gap[i],
                                )
                            )
                    # 最差相对排名再按单一路径逐日记录复算，校验买入故障前收益不变。
                    score, path = run_cases(k, cases[j : j + 1], True)
                    length = int(cases[j, 0]) - src.lo(b)
                    np.testing.assert_allclose(score[0, :5], z[j], rtol=0, atol=1.0e-9)
                    np.testing.assert_array_equal(
                        path[0, :length], ret[TAGS.index(k), :length]
                    )
                print("首根分钟漏单", b, label, degree, flush=True)
    return c.join(out)

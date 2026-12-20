"""相对 v4 的对数增长和风险差分解。以相同首名合成所有开关组合，完整记账。

空仓等分给完全相同的两本 v4 账可逐日复现单仓。资格、基础预算是一组，组内按
先判断该买不买，再调倍率的顺序拆分。其余开关用所有顺序的边际差平均。
"""

from __future__ import annotations

from dataclasses import replace
from math import comb

import numpy as np
import pandas as pd

from research.rotation_v4_20261220 import stress

from .. import common as c
from .. import pair, rules, secondary
from . import library as lib

FACTORS = (
    "stock_budget",
    "bid",
    "ask",
    "clock",
    "trail",
    "renew",
    "protect",
    "split",
    "fund",
)
N = 1 << len(FACTORS)
H = N // 2
METRICS = ("log", "dd", "win", "sharpe", "exposure")
CHOICES = (
    "GH40",
    "GH45",
    "F",
    "FI",
    "FC",
    "F85",
    "FIC",
    "D7_45",
    "D6_45",
    "MaxA",
    "FB",
)
MODES = ("matched", "five", "late", "joint_late", "hard")
SCENES = ("all", "alerts")


def base(t):
    # 第 0、1 份为原 K 两侧预算，2 和 3 本轮只在副本中指可参加的日子，不调幅。
    budget = t.t.budget.copy()
    budget[0, 2:4] = (budget[0, 0:2] > 0).astype(float)
    assert set(np.unique(budget[0, 5])).issubset({0.0, 1.0})
    return replace(t, feed=t.feed._replace(t=t.t._replace(budget=budget)))


def matrix(s, p):
    rows = []
    for leg in (0, 1):
        a = np.flatnonzero((s.t.code >= 0) & (s.t.leg == leg))
        options = {pair.active(p, s, i) for i in a}
        assert len(options) == 1
        rows.append(rules.vector(next(iter(options))))
    book = np.repeat(np.asarray(rows)[None, :, :], N + H, axis=0)
    mask = np.r_[np.arange(N), 2 * np.arange(H)]
    for j in (0, 1):
        q = book[:, :, j * 29 : (j + 1) * 29]
        q[mask % 2 == 0, :, 0] = 5
        q[mask % 2 == 0, :, 25] = 100
        q[N:, :, 0] = j + 2
        for i, indices, values in (
            (1, (1, 2), (50, 0)),
            (2, (6, 7), (0, 0)),
            (3, (3, 4), (6, 4)),
            (4, (5,), (3,)),
            (5, (8,), (0,)),
            (6, (16,), (0,)),
            (7, (19,), (0,)),
        ):
            for field, value in zip(indices, values, strict=True):
                q[(mask & (1 << i)) == 0, :, field] = value
    book[(mask & (1 << 8)) == 0, :, 59] = 0
    assert (book[:, :, [58 + 5]] == 50).all()
    return (
        np.ascontiguousarray(book[:, :, :58].reshape(N + H, 2, 2, 29)),
        np.ascontiguousarray(book[:, :, 58:]),
    )


def differences(values):
    assert values.shape[0] == N + H
    out = []
    for i, field in enumerate(FACTORS):
        flag = 1 << i
        u = np.arange(N)
        low = u[(u & flag) == 0]
        w = np.array(
            [
                1.0 / len(FACTORS) / comb(len(FACTORS) - 1, int(z).bit_count())
                for z in low
            ]
        )
        assert abs(w.sum() - 1) < 1e-12
        before = values[low]
        after = values[low + flag]
        if field == "stock_budget":
            middle = values[N:]
            for k, v in (
                ("eligibility", middle - before),
                ("multiplier", after - middle),
            ):
                out.append((k, w @ v))
        else:
            out.append((field, w @ (after - before)))
    np.testing.assert_allclose(
        sum(y for k, y in out), values[N - 1] - values[0], atol=1e-11, rtol=0
    )
    return out


def run(data, config):
    raw = c.strict(data)
    panels = {k: (s, p) for k, s, p in lib.books(raw, config)}
    v4 = panels["v4"][1]
    out = c.collection()
    alerts = next(t for key, m, t in stress.events(raw) if key == "headlines")
    for b in lib.CUTS:
        start = raw.lo(b)
        for k in CHOICES:
            src, p = panels[k]
            x = base(src)
            mat = matrix(x, p)
            for m in MODES:
                for scope in SCENES if m == "matched" else ("all",):
                    fail = alerts if scope == "alerts" else None
                    stats, returns = secondary.batch(x, mat, b, m, fail, trace=True)
                    for ii, ref, q, model in ((0, "v4", raw, v4), (N - 1, k, src, p)):
                        stat, g, *_ = c.simulate(q, ref, model, b, m, fail)
                        np.testing.assert_allclose(
                            np.cumprod(1 + returns[ii]), g.nav, atol=1e-10, rtol=0
                        )
                        np.testing.assert_allclose(
                            stats[ii, :7], stat.to_numpy()[:7], atol=1e-10, rtol=0
                        )
                    fields = np.column_stack(
                        [np.log1p(stats[:, 0]), stats[:, [1, 2, 4, 6]]]
                    )
                    keys = list(METRICS)
                    # 各年沿同一条账户路径，只把贡献按日期切开。
                    year = x.days[start:] // 10000
                    for j in np.unique(year):
                        fields = np.column_stack(
                            [fields, np.log1p(returns[:, year == j]).sum(axis=1)]
                        )
                        keys.append("Y" + str(j))
                    meta = dict(start=b, tag=k, mode=m, scope=scope)
                    for field, v in differences(fields):
                        out["allocation"].append(
                            dict(
                                **meta,
                                component=field,
                                **dict(zip(keys, v, strict=True)),
                            )
                        )
                    out["totals"].append(
                        dict(
                            **meta,
                            positions=len(stats),
                            base=stats[0, 0],
                            actual=stats[N - 1, 0],
                            **dict(zip(keys, fields[N - 1] - fields[0], strict=True)),
                        )
                    )
                    if scope == "all" and m == "matched":
                        out["details"].append(
                            pd.DataFrame(fields, columns=keys).assign(
                                **meta, position=np.arange(len(fields))
                            )
                        )
            print("收益分解", b, k, flush=True)
    return c.join(out)

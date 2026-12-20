"""用规则子集逐一重算，按所有加入顺序的平均差异解释双 K 四日到 L35 的变化。
不使用子集挑选策略。同步买单落空只在执行时施加，发出旧股卖单时仍然未知。
"""

from __future__ import annotations

from math import comb

import numpy as np
import pandas as pd

from . import capital, effects, graded, inputs, storage
from . import engine as e
from . import rules as r

NAMES = ("fast", "slow", "extend", "protect", "split", "rotate", "budget")
K = len(NAMES)
M = 1 << K
ROTATE = 1 << NAMES.index("rotate")
FIELDS = ("log", "safer", "win", "sharpe")
# 1..127 是规则子集。增加 64 个只改变卖法、同步买入被拒的反事实。
DROPPED = tuple(i for i in range(M) if i & ROTATE)
ORDER = tuple(range(M)) + tuple(i + M for i in DROPPED)


def program(data):
    prior = r.OLD["KK4"]
    src = graded.source()
    active = src["H10"]
    held = src["H0"]
    budget = capital.funds(data, [graded.NAMES["L35"][1]])[0]
    for i in range(M):
        rule = (active if i & ROTATE else held).left
        left = rule._replace(
            life=rule.life if i & 1 else prior.left.life,
            extra=rule.extra if i & 4 else 0,
            protect=rule.protect if i & 8 else 0,
        )
        right = (active.right if i & 16 else prior.right)._replace(
            life=active.right.life if i & 2 else prior.right.life
        )
        policy = r.Plan(left, right, prior.funds)
        yield capital.daily(data, policy, budget) if i & 64 else policy


def weights():
    # 每项前面有 m 个其他改动时，每个具体子集占所有顺序 1/(7*C(6,m))。
    w = np.zeros((K + 2, len(ORDER)))
    for a in range(K):
        for i in range(M):
            if i & (1 << a):
                continue
            j = i + (1 << a)
            v = 1.0 / (K * comb(K - 1, i.bit_count()))
            w[a, j] += v
            w[a, i] -= v
            if 1 << a == ROTATE:
                mid = ORDER.index(M + j)
                w[-2, mid] += v
                w[-2, i] -= v
                w[-1, j] += v
                w[-1, mid] -= v
    goal = np.zeros(len(ORDER))
    goal[M - 1] = 1.0
    goal[0] = -1.0
    np.testing.assert_allclose(w[:K].sum(0), goal, atol=1e-12)
    np.testing.assert_allclose(w[-2] + w[-1], w[NAMES.index("rotate")], atol=1e-12)
    return w


def scores(g):
    levels = np.r_[1.0, g.nav.to_numpy()]
    ret = levels[1:] / levels[:-1] - 1
    n = g.n.sum()
    return [
        np.log(levels[-1]),
        (levels / np.maximum.accumulate(levels) - 1).min(),
        g.win.sum() / max(1, n),
        ret.mean() * np.sqrt(242) / max(ret.std(ddof=1), 1e-10),
    ]


def sample(g):
    out = [scores(g)]
    for year, h in g.groupby(g.index // 10000):
        start = g.index.get_loc(h.index[0])
        base = g.nav.iloc[start - 1] if start else 1.0
        out.append(scores(h.assign(nav=h.nav / base)))
    np.testing.assert_allclose(np.sum([x[0] for x in out[1:]]), out[0][0], atol=1e-12)
    return np.array(out)


def contributions(values, w):
    x = np.einsum("ij,j...->i...", w, values, optimize=False)
    np.testing.assert_allclose(x[:K].sum(0), values[M - 1] - values[0], atol=1e-10)
    np.testing.assert_allclose(x[-2] + x[-1], x[NAMES.index("rotate")], atol=1e-10)
    return x


def bridge(data, start, end, mode, archive):
    main = start == inputs.FIRST and mode == "matched"
    models = list(program(data))
    ev = e.faults(data.t)
    ev[:, 3] = 1
    all_stats = []
    sources = []
    for i in ORDER:
        path = e.run(data, models[i % M], start, mode, ev if i >= M else None, end=end)
        stat, nav = path[:2]
        if main:
            sources.append(effects.attr(data, path).sum(1))
        stats = sample(nav) if main else np.asarray([scores(nav)])
        np.testing.assert_allclose(
            stats[0], [np.log1p(stat.gain), -stat.dd, stat.win, stat.sharpe], atol=1e-10
        )
        if start == inputs.FIRST and i in (0, M - 1, M - 1 - ROTATE):
            key = {0: "KK4", M - 1: "L35", M - 1 - ROTATE: "L35_hold"}[i]
            check = archive.loc[key, mode]
            np.testing.assert_allclose(
                stat[e.FIELDS].values, check[e.FIELDS].to_numpy(float), atol=1e-9
            )
        all_stats.append(stats)
    values = np.asarray(all_stats)
    w = weights()
    part = contributions(values, w)
    only = []
    rows = []
    years = [0, 2023, 2024, 2025, 2026] if main else [0]
    assert len(years) == values.shape[1]
    tasks = (*NAMES, "sale", "entry")
    checks = []
    for t, year in enumerate(years):
        info = dict(mode=mode, origin=start, year=year)
        for m, col in enumerate(FIELDS):
            a = values[:, t, m]
            checks.append(
                dict(
                    **info, metric=col, base=a[0], final=a[M - 1], diff=a[M - 1] - a[0]
                )
            )
            for j, key in enumerate(tasks):
                if j < K:
                    src = np.array([i for i in range(M) if not i & (1 << j)])
                    dst = src + (1 << j)
                elif key == "sale":
                    src = np.array(DROPPED) - ROTATE
                    dst = np.arange(M, len(ORDER))
                else:
                    src = np.arange(M, len(ORDER))
                    dst = np.array(DROPPED)
                v = a[dst] - a[src]
                rows.append(
                    dict(
                        **info,
                        metric=col,
                        rule=key,
                        average=part[j, t, m],
                        first=v[0],
                        last=v[-1],
                        least=v.min(),
                        most=v.max(),
                        up=(v > 1e-10).sum(),
                        down=(v < -1e-10).sum(),
                        flat=(np.abs(v) <= 1e-10).sum(),
                    )
                )
    if main:
        sources = np.array(sources)
        x = contributions(sources, w)
        np.testing.assert_allclose(x.sum(1), part[:, 0, 0], atol=1e-10)
        for i in np.flatnonzero(np.abs(sources).max(0) > 1e-13):
            assert data.t.code[i] >= 0
            only.append(
                dict(
                    signal=data.days[i],
                    buy=data.days[i + 1],
                    symbol=data.names[data.t.code[i]],
                    base=sources[0, i],
                    final=sources[M - 1, i],
                    diff=sources[M - 1, i] - sources[0, i],
                    **dict(zip(tasks, x[:, i], strict=True)),
                )
            )
    return rows, checks, only


def run(data, old):
    archive = pd.concat(
        [storage.get(k, "scenarios") for k in ("catalog", "graded")]
    ).set_index(["tag", "mode"])
    counts = []
    entries = []
    check = []
    for g, d, end, modes in [
        (
            data,
            inputs.FIRST,
            None,
            ("matched", "direct", "joint", "late", "joint_late", "hard", "hard_late"),
        ),
        (data, inputs.DIRECT, None, ("matched", "joint_late")),
        (data, 20170101, 20230101, ("matched", "direct")),
        (old, 20110101, 20170101, ("matched", "direct")),
    ]:
        for mode in modes:
            rows, checks, only = bridge(g, d, end, mode, archive)
            counts.extend(rows)
            check.extend(checks)
            entries.extend(only)
            print("分解", d, mode, len(ORDER), flush=True)
    return dict(
        effects=pd.DataFrame(counts),
        check=pd.DataFrame(check),
        entries=pd.DataFrame(entries),
    )

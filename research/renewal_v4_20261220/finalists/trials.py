"""全网格对称符号压力及折半排名诊断。均为既有固定路径的事后检验，不产生交易参数。"""

from __future__ import annotations

from hashlib import sha256
from itertools import combinations

import numpy as np
import pandas as pd
from numba import njit, prange

from .. import common as c
from .. import secondary
from ..inputs import DIRECT
from . import grid
from . import library as lib

T = 12
CHUNK = 8192
BATCH = 512
REF = ("v4", "L45_U", "KK4", "GH40", "GH45")


def profiles(src, params, b, picks, out):
    """相同实盘顺序的连续净值先记完，再把对数收益聚合到相邻的十二个等长分块。"""
    s = grid.factors(src)
    days = src.days[src.lo(b) :]
    cuts = np.arange(T + 1) * len(days) // T
    x = np.empty((grid.SIZE, T))
    for j in range(T):
        out["cuts"].append(
            dict(
                start=b,
                block=j,
                first=days[cuts[j]],
                last=days[cuts[j + 1] - 1],
                days=cuts[j + 1] - cuts[j],
            )
        )
    assert max(np.diff(cuts)) - min(np.diff(cuts)) <= 1
    dig = sha256()
    for i in range(0, grid.SIZE, CHUNK):
        z = slice(i, i + CHUNK)
        a, y = secondary.batch(s, tuple(t[z] for t in params), b, trace=True)
        x[z] = np.add.reduceat(np.log1p(y), cuts[:-1], axis=1)
        np.testing.assert_allclose(
            x[z].sum(axis=1), np.log1p(a[:, 0]), atol=1e-10, rtol=0
        )
        dig.update(np.rint(a * 1e8).astype("<i8").tobytes())
    name = "auc" if b == DIRECT else "reg"
    ref = picks[(picks.stage == name) & (picks["mode"] == "matched")]
    assert dig.hexdigest() == ref.digest.item()
    print("连续净值分块", b, dig.hexdigest()[:10], flush=True)
    return x, cuts


def options():
    sets = np.array(list(combinations(range(T), T // 2)), dtype=np.int32)
    signs = 1 - 2 * ((np.arange(2**T)[:, None] >> np.arange(T)) & 1).astype(float)
    assert len(sets) == 924 and signs.shape == (4096, 12)
    return sets, signs


@njit(cache=True, parallel=True)
def outer(x, groups, signs):
    """折半只投影，不允许在测试半段重选。符号检验对每个符号分别取整个网格最大统计量。"""
    n = (len(x) + BATCH - 1) // BATCH
    highest = np.full((n, len(signs)), -1.0e15)
    best = np.full((n, len(groups)), -1.0e15)
    where = np.zeros((n, len(groups)), np.int32)
    for j in prange(n):
        # 十二个符号拆成两个六位，先算两个六维内积再相加。
        a = np.zeros(64)
        b = np.zeros(64)
        for i in range(j * BATCH, min((j + 1) * BATCH, len(x))):
            for u in range(64):
                y = z = 0.0
                for k in range(6):
                    y += x[i, k] * signs[u, k]
                    z += x[i, 6 + k] * signs[u, k]
                a[u], b[u] = y, z
            for hi in range(64):
                for low in range(64):
                    p = (hi << 6) + low
                    highest[j, p] = max(highest[j, p], a[low] + b[hi])
            for r in range(len(groups)):
                value = 0.0
                for k in range(6):
                    value += x[i, groups[r, k]]
                # 相同收益时取原网格先出现的索引。
                value = np.rint(value * 1e10) * 1e-10
                if value > best[j, r]:
                    best[j, r] = value
                    where[j, r] = i
    return highest, best, where


@njit(cache=True, parallel=True)
def places(x, groups, win):
    n = len(groups)
    result = np.zeros((n, 4))
    for j in prange(n):
        # 组合用字典序列出。序号相反的位置恰好为互补子集。
        selected = win[n - 1 - j]
        score0 = 0.0
        for k in range(6):
            score0 += x[selected, groups[j, k]]
        better = tie = 0
        cross = 0.0
        for i in range(len(x)):
            v = 0.0
            for k in range(6):
                v += x[i, groups[j, k]]
            cross += v
            if v > score0 + 1e-10:
                better += 1
            elif abs(v - score0) <= 1e-10:
                tie += 1
        result[n - 1 - j, 0] = score0
        result[n - 1 - j, 1] = cross / len(x)
        result[n - 1 - j, 2] = 1 - (better + 0.5 * tie) / len(x)
        result[n - 1 - j, 3] = tie
    return result


def diagnose(x, b, panels, cuts, out):
    groups, signs = options()
    assert all(set(k) | set(r) == set(range(T)) for k, r in zip(groups, groups[::-1]))
    high, a, idx = outer(x, groups, signs)
    maximum = high.max(axis=0)
    best = idx[np.argmax(a, axis=0), np.arange(len(groups))]
    y = places(x, groups, best)
    for j in (0, 1, 10, 45, 999, 2401, 4095):
        assert abs(maximum[j] - (x @ signs[j]).max()) < 1e-10
    for j in (0, 73, 898, 923):
        i = best[j]
        score0 = x[:, groups[j]].sum(axis=1)
        assert score0.max() - score0[i] < 1.1e-10
        test = x[:, groups[-1 - j]].sum(axis=1)
        assert abs(y[j, 0] - test[i]) < 1e-11
        pct = (
            (test < test[i] - 1e-10).sum() + 0.5 * (abs(test - test[i]) <= 1e-10).sum()
        ) / len(test)
        assert abs(pct - y[j, 2]) < 1e-10
    fit = a.max(axis=0)
    out["splits"].append(
        pd.DataFrame(
            dict(
                start=b,
                fold=np.arange(len(groups)),
                train=[" ".join(map(str, h)) for h in groups],
                row=best,
                train_log=fit,
                test_log=y[:, 0],
                test_mean=y[:, 1],
                percentile=y[:, 2],
                ties=y[:, 3],
            )
        )
    )
    out["half"].append(
        dict(
            start=b,
            positions=len(x),
            splits=len(groups),
            unique=len(np.unique(best)),
            below_half=(y[:, 2] < 0.5).mean(),
            below_mean=(y[:, 0] < y[:, 1]).mean(),
            negative=(y[:, 0] < 0).mean(),
            median_percentile=np.median(y[:, 2]),
            median_gap=np.median(fit - y[:, 0]),
            train=np.mean(fit),
            test=np.mean(y[:, 0]),
            population=np.mean(y[:, 1]),
        )
    )
    # 固定账户的成对统计和对全族取最大值的统计使用相同块符号。完整账户进入分块，不按胜负挑选。
    paths = {}
    for k, s, p in panels:
        nav = c.simulate(s, k, p, b)[1].nav.to_numpy()
        paths[k] = np.add.reduceat(np.diff(np.log(np.r_[1.0, nav])), cuts[:-1])
        for j, v in enumerate(paths[k]):
            out["returns"].append(dict(tag=k, start=b, block=j, log_gain=v))
    for ref in REF:
        values = maximum - signs @ paths[ref]
        for k, t in paths.items():
            if k == ref:
                continue
            d = t - paths[ref]
            comp = signs @ d
            # 网格外的参照与滚动路径单独注明，即便如此也把自身与网格一起算入上界。
            both = np.maximum(values, comp)
            plain = (comp >= d.sum() - 1e-10).mean()
            corrected = (both >= d.sum() - 1e-10).mean()
            assert corrected >= plain
            out["signs"].append(
                dict(
                    start=b,
                    tag=k,
                    ref=ref,
                    tests=len(comp),
                    positions=len(x),
                    delta=d.sum(),
                    positive=(d > 1e-10).sum(),
                    negative=(d < -1e-10).sum(),
                    active=(abs(d) > 1e-10).sum(),
                    p_pair=plain,
                    p_max=corrected,
                    cut=np.quantile(both, 0.95),
                    worst=d.min(),
                    best=d.max(),
                    omit_best=d.sum() - d.max(),
                    omit_two=d.sum() - np.sort(d)[-2:].sum(),
                )
            )
        out["peaks"].append(
            pd.DataFrame(
                dict(start=b, ref=ref, index=np.arange(len(signs)), maximum=values)
            )
        )
    print("成对全族符号与折半复核", b, len(best), flush=True)


def run(data, config, digests):
    src = c.strict(data)
    params, _ = grid.matrix()
    panels = list(lib.books(src, config))
    out = c.collection()
    for b in lib.CUTS:
        x, cuts = profiles(src, params, b, digests, out)
        diagnose(x, b, panels, cuts, out)
        del x
    return c.join(out)

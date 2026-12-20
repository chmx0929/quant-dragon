"""对完整主网格穷举季度共同换号。共同基准平移与取最大可交换，标准化后另行重算。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit, prange

from research.ladder_v4_20261220.inference import monthly

from .designs import NS, G
from .execution import BASES, POLICIES
from .sweep import Grid, quote_path


@njit(cache=True, parallel=True)
def quarterly(days, bars, p, cool, calm, prices, offers, w, lo, marks):
    """每季度末持仓以当时收盘估值。已结清仓位作下一笔的基数。"""
    m = len(marks)
    n = w.shape[1]
    out = np.empty((len(prices) * n, m))
    for i in prange(len(prices)):
        x = quote_path(
            days, bars, p, cool, calm, lo, len(days), prices[i], offers[i], 0
        )
        last = np.ones(n)
        book = np.ones(n)
        q = 0
        src = -1
        paid = 1.0
        for t in range(len(x)):
            if x[t, 10] > 0:
                src = int(x[t, 14])
                paid = x[t - 1, 0]
            end = marks[q] == t
            if x[t, 3] > 0 or end:
                ret = x[t, 0] / paid - 1.0 if x[t, 3] > 0 or x[t, 6] > 0 else 0.0
                for j in range(n):
                    nav = book[j] * (1 + ret * w[src, j]) if ret != 0.0 else book[j]
                    if x[t, 3] > 0:
                        book[j] = nav
                    if end:
                        out[i * n + j, q] = np.log(nav / last[j])
                        last[j] = nav
            if end:
                q += 1
    return out


def signs(n):
    return 1.0 - 2.0 * ((np.arange(2**n)[:, None] >> np.arange(n)) & 1)


@njit(cache=True)
def sums(v, o, n, x):
    """二分生成全部正负加总。编号按位从低到高，零代表原样保留。"""
    x[0] = 0.0
    for j in range(n):
        a = v[o + j]
        w = 1 << j
        for k in range(w):
            x[w + k] = x[k] - a
            x[k] += a


@njit(cache=True, parallel=True)
def envelope(x, base, standard, lower, workers):
    # 精确分支定界。前 8 位相同的 128 个结果共享下界，后 7 项的绝对值之和给出上界。
    out = np.empty((workers, 128, 256))
    for part in prange(workers):
        left = np.empty(256)
        right = np.empty(128)
        a = np.empty(15)
        bottom = np.empty(256)
        peaks = lower.T.copy()
        for ix in range(part, len(x), workers):
            if (ix - part) % (256 * workers) == 0:
                for i in range(256):
                    m = peaks[i, 0]
                    for j in range(1, 128):
                        m = min(m, peaks[i, j])
                    bottom[i] = m
            norm = 0.0
            for t in range(15):
                a[t] = x[ix, t] - base[t]
                norm += a[t] * a[t]
            if standard:
                if norm <= 1.0e-22:
                    for t in range(15):
                        a[t] = 0.0
                else:
                    weight = 1 / np.sqrt(norm)
                    for t in range(15):
                        a[t] *= weight
            high = 0.0
            for t in range(8, 15):
                high += abs(a[t])
            sums(a, 0, 8, left)
            ready = False
            for i in range(256):
                if left[i] + high < bottom[i] - 1e-12:
                    continue
                if not ready:
                    sums(a, 8, 7, right)
                    ready = True
                for j in range(128):
                    peaks[i, j] = max(peaks[i, j], left[i] + right[j])
        out[part] = peaks.T
    return out


def maxima(x, base, standard):
    start = np.arange(0, len(x), max(1, len(x) // 2048))
    seed = x[start] - base
    if standard:
        norm = np.linalg.norm(seed, axis=1)
        seed[norm <= 1e-11] = 0
        seed /= np.maximum(norm, 1e-11)[:, None]
    sig = signs(15)
    floor = np.full(len(sig), -1e5)
    for block in np.array_split(seed, 16):
        if len(block):
            np.maximum(floor, (sig @ block.T).max(1), out=floor)
    res = envelope(x, base, standard, floor.reshape(128, 256), 20)
    return res.max(axis=0).ravel()


def run(lab, q, sel):
    full = Grid(lab)
    a = lab.a
    lo = a.days.searchsorted(G)
    dates = a.days[lo:]
    quarter = dates // 10000 * 4 + (dates // 100 % 100 - 1) // 3
    marks = np.flatnonzero(np.r_[np.diff(quarter) != 0, True])
    assert len(marks) == 15
    x = quarterly(
        a.days,
        a.x.bars,
        a.p,
        a.cool,
        a.calm,
        full.prices,
        full.offers,
        full.weights,
        lo,
        marks,
    )
    assert x.shape == (NS, 15) and np.isfinite(x).all()
    obs = {k: monthly(q, k, G).reshape(15, 3).sum(1) for k in q}
    for k, j in sel.items():
        if k in obs:
            np.testing.assert_allclose(x[j], obs[k], atol=1e-11)
    s = signs(15)
    z = np.zeros(15)
    rand = np.random.default_rng(20261220031)
    sample = x[rand.integers(len(x), size=1107)]
    raw = obs["D2"]
    for standard, reference in ((False, z), (True, raw)):
        check = sample - reference
        if standard:
            check /= np.maximum(1e-11, np.linalg.norm(check, axis=1))[:, None]
        brute = np.vstack(
            [(s[i : i + 1024] @ check.T).max(axis=1) for i in range(0, len(s), 1024)]
        ).ravel()
        np.testing.assert_allclose(
            brute, maxima(sample, reference, standard), atol=1e-10
        )
    plain = maxima(x, z, False)
    print("已穷举全部主网格的季度对数收益换号。", flush=True)
    scaled = maxima(x, raw, True)
    np.testing.assert_allclose(plain[0], obs["Best"].sum(), atol=1e-10)
    # 低成本抽查全部格点在几组不同符号下的最大值，独立于加总和界限剪枝。
    for index in (0, 1, 1357, 15063, 32767):
        best = -1e9
        for block in np.array_split(x, 100):
            diff = block - raw
            v = (diff @ s[index]) / np.maximum(1e-11, np.linalg.norm(diff, axis=1))
            best = max(best, v.max())
        np.testing.assert_allclose(plain[index], (x @ s[index]).max(), atol=1e-10)
        np.testing.assert_allclose(scaled[index], best, atol=1e-9)
    sig = pd.DataFrame(dict(mask=np.arange(len(s)), max_raw=plain, max_scaled=scaled))
    # 全部个案的原始季度差已在 blocks 中，可以按位重建，避免额外存储重复矩阵。
    for k in BASES:
        sig[k] = s @ obs[k]
    data = []
    for base in BASES:
        for metric in ("log", "norm") if base == "D2" else ("log",):
            maximum = plain - s @ obs[base] if metric == "log" else scaled
            choices = [k for k in POLICIES if k in sel]

            def values(k):
                a = obs[k] - obs[base]
                if metric == "norm":
                    if np.linalg.norm(a) <= 1e-11:
                        return np.zeros(len(s))
                    a /= np.linalg.norm(a)
                return s @ a

            fixed_max = np.max(
                [values(k) for k in ("D2", "A", "P", "E", "AP", "AE", "PE", "APE")],
                axis=0,
            )
            assert np.all(maximum >= fixed_max - 1e-9)
            for k in choices:
                v = values(k)
                assert np.all(maximum >= v - 1e-9)
                observed = v[0]
                data.append(
                    dict(
                        base=base,
                        metric=metric,
                        tag=k,
                        observed=observed,
                        draws=len(s),
                        profiles=NS,
                        single=(v >= observed - 1e-9).mean(),
                        eight=(fixed_max >= observed - 1e-9).mean()
                        if k in ("D2", "A", "P", "E", "AP", "AE", "PE", "APE")
                        else np.nan,
                        grid=(maximum >= observed - 1e-9).mean(),
                        max_observed=maximum[0],
                        median=np.median(maximum),
                        p95=np.quantile(maximum, 0.95),
                    )
                )
    return dict(
        multitest=pd.DataFrame(data),
        envelope=sig,
        blocks=pd.DataFrame(dict(end=dates[marks], **obs)),
    )

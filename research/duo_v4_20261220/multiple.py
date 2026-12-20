"""主网格季度重估与完整共同符号枚举。按上三角分块，不保存数 GB 的临时路径。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
import pandas as pd
from numba import njit, prange

from research.d2w_v4_20261220 import multiple as old

from . import basis as b
from . import kernel as h
from . import portfolio as po
from . import suite


def quarter(d):
    d = np.asarray(d)
    return d // 10000 * 4 + (d // 100 % 100 - 1) // 3


def collect(day, nav):
    u = quarter(day)
    last = np.r_[u[:-1] != u[1:], True]
    assert last.sum() == 15
    x = np.log(nav[..., last])
    return np.diff(x, axis=-1, prepend=0.0)


@njit(cache=True)
def logcurve(x, y, quarter, weights, out):
    # 对同一次双空后的增长，直到再次双空才结算。跨季持有时仅划分统计不移动资金。
    size = len(weights)
    base = np.ones(size)
    before = np.ones(size)
    left = right = 1.0
    for i in range(len(x)):
        flat = not (x[i, 1] or y[i, 1])
        end = i + 1 == len(x) or quarter[i + 1] != quarter[i]
        if flat or end:
            a = x[i, 0] / left
            c = y[i, 0] / right
            for j in range(size):
                v = base[j] * (a * weights[j] + c * (1.0 - weights[j]))
                if end:
                    out[j, quarter[i]] = np.log(v / before[j])
                    before[j] = v
                if flat:
                    base[j] = v
            if flat:
                left = x[i, 0]
                right = y[i, 0]


@njit(cache=True, parallel=True)
def batch(raw, ids, quarters, part, start, end):
    m = len(ids)
    size = len(part)
    n = (end - start) * (2 * m - 1 - start - end) // 2
    out = np.zeros((size * n, 15))
    for i in prange(start, end):
        idx = (i - start) * (2 * m - 1 - start - i) // 2
        for j in range(i + 1, m):
            off = size * (idx + j - i - 1)
            logcurve(raw[ids[i]], raw[ids[j]], quarters, part, out[off : off + size])
    return out


def normalize(x, base, standard):
    v = x - base
    if not standard:
        return v
    n = np.linalg.norm(v, axis=1, keepdims=True)
    return np.where(n < 1.0e-11, 0.0, v / np.maximum(n, 1.0e-11))


def brute(x, base, standard, sig):
    z = normalize(x, base, standard)
    result = np.full(len(sig), -1e5)
    for i in range(0, len(z), 64):
        np.maximum(result, (sig @ z[i : i + 64].T).max(axis=1), out=result)
    return result


def verify(t, rules, raw, ids, marks):
    c = np.empty((9, 15))
    records = []
    rng = np.random.default_rng(20261220269)
    tests = [
        (r.left, r.right, r.part, r.kind)
        for r in suite.table("picks").query('window=="reg"').itertuples()
    ]
    tests.extend(
        (int(i), int(j), int(k), "random")
        for i, j, k in rng.integers(0, [len(ids), len(ids), 9], size=(110, 3))
    )
    for i, j, k, kind in tests:
        g, _, _ = po.view(t, b.Pair(rules[i], rules[j], b.SHARES[k]))
        expected = collect(g.index, g.nav.to_numpy())
        logcurve(raw[ids[i]], raw[ids[j]], marks, b.SHARES, c)
        np.testing.assert_allclose(c[k], expected, atol=1.0e-10)
        records.append(
            dict(
                kind=kind,
                left=i,
                right=j,
                part=k,
                err=np.abs(c[k] - expected).max(),
                total=c[k].sum(),
            )
        )
    return pd.DataFrame(records)


def full(a, q, opts, curves):
    rules = b.design(q)
    t, book = b.block(a, rules)
    j = t.day.searchsorted(b.G)
    raw, ids, m = h.pool(t, book, j, "matched")
    marks = quarter(m * 100 + 1)
    marks = marks - marks[0]
    assert list(np.unique(marks)) == list(range(15))
    check = verify(a.tape, rules, raw, ids, marks)
    z = h.records(t, book, j, 0)
    singles = collect(t.day[j:], z[:, :, 0])
    del z
    anchor = singles[b.identity("W", q)]
    np.testing.assert_allclose(anchor, curves.loc["W"].to_numpy(), atol=1e-10)
    sig = old.signs(15)
    ref = {
        "W": anchor,
        "K": singles[b.identity("K", q)],
        "Original": curves.loc["Original"].to_numpy(),
    }
    extra = curves.to_numpy()
    configurations = [(k, h0) for k in ref for h0 in (False, True)]
    first = {k: old.maxima(singles, ref[k[0]], k[1]) for k in configurations}
    peaks = {k: v.copy() for k, v in first.items()}
    count = 0
    rng = np.random.default_rng(20261220267)
    scans = []
    for start in range(0, len(ids) - 1, 144):
        end = min(len(ids) - 1, start + 144)
        v = batch(raw, ids, marks, b.SHARES, start, end)
        assert np.isfinite(v).all()
        # 逐块验证首尾和随机索引对照直接算的季度贡献，防止错位、丢号或重复。
        for i in {start, end - 1, int(rng.integers(start, end))}:
            for r in {i + 1, len(ids) - 1}:
                expected = np.zeros((9, 15))
                logcurve(raw[ids[i]], raw[ids[r]], marks, b.SHARES, expected)
                off = 9 * (
                    (i - start) * (2 * len(ids) - 1 - start - i) // 2 + r - i - 1
                )
                np.testing.assert_array_equal(v[off : off + 9], expected)
        for key in configurations:
            base = ref[key[0]]
            scaled = key[1]
            if not start:
                tiny = v[rng.integers(0, len(v), size=84)]
                approx = old.maxima(tiny, base, scaled)
                np.testing.assert_allclose(
                    approx, brute(tiny, base, scaled, sig), atol=1e-10
                )
                heads = v[:: max(len(v) // 1024, 1)]
                peaks[key] = np.maximum(peaks[key], brute(heads, base, scaled, sig))
            best = (
                old.envelope(v, base, scaled, peaks[key].reshape(128, 256), 24)
                .max(axis=0)
                .ravel()
            )
            np.maximum(peaks[key], best, out=peaks[key])
        count += len(v)
        scans.append(
            dict(
                start=start,
                end=end,
                rows=len(v),
                peak=np.max(v.sum(axis=1)),
                sha256=sha256(v).hexdigest(),
            )
        )
        print("逐季共同符号", count, flush=True)
        del v
    assert count == len(rules) * (len(rules) - 1) // 2 * len(b.SHARES)
    upper = suite.table("annual", "accounts")
    annual = upper[
        (upper.year == 0) & (upper.origin == b.G) & (upper["mode"] == "matched")
    ].set_index("tag")
    np.testing.assert_allclose(
        np.expm1(max(z["peak"] for z in scans)),
        annual.loc["peak_gain", "gain"],
        atol=1.0e-9,
    )
    results = []
    bounds = []
    allmax = {}
    for key in configurations:
        name, scaled = key
        base = ref[name]
        outer = np.maximum(peaks[key], brute(extra, base, scaled, sig))
        increased = normalize(extra, base, scaled)
        allmax[name + ("_norm" if scaled else "_log")] = outer
        for title, scores in (
            ("solo", first[key]),
            ("primary", peaks[key]),
            ("all", outer),
        ):
            value = scores[0]
            bounds.append(
                dict(
                    reference=name,
                    scaled=scaled,
                    grid=title,
                    observed=value,
                    bigger=(scores >= value - 1.0e-11).mean(),
                    p50=np.median(scores),
                    p95=np.quantile(scores, 0.95),
                )
            )
        for tag, row in zip(curves.index, increased, strict=True):
            if tag == name:
                continue
            stat = sig @ row
            value = stat[0]
            results.append(
                dict(
                    tag=tag,
                    reference=name,
                    scaled=scaled,
                    value=value,
                    positive=(curves.loc[tag].to_numpy() > base + 1e-10).sum(),
                    individual=np.mean(stat >= value - 1.0e-11),
                    solo=np.mean(first[key] >= value - 1.0e-11),
                    primary=np.mean(peaks[key] >= value - 1.0e-11),
                    extended=np.mean(outer >= value - 1.0e-11),
                )
            )
    return dict(
        quarters=curves.reset_index(),
        maxima=pd.DataFrame(allmax).rename_axis("sign").reset_index(),
        family=pd.DataFrame(bounds),
        multiplicity=pd.DataFrame(results),
        quarter_sample=check,
        quarter_blocks=pd.DataFrame(scans),
    )

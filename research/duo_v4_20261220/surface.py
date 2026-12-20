"""完整双边网格。分数按窗口独立计算，训练前物理裁掉将来的行情、仓位和穿价信息。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from research.multi_v4_20261220.rules import TICKS

from . import basis as b
from . import kernel as h


def neighborhood(dims, groups=1):
    index = np.arange(groups * np.prod(dims)).reshape((groups, *dims))
    out = []
    for axis in range(1, len(index.shape)):
        for direction in [-1, 1]:
            z = np.roll(index, direction, axis=axis)
            where = [slice(None)] * index.ndim
            where[axis] = 0 if direction > 0 else -1
            z[tuple(where)] = -1
            out.append(z.ravel())
    return np.column_stack(out).astype(np.int32)


@njit(cache=True, parallel=True)
def update(tot, worst, eligible, vals, ids, ref):
    for i in prange(len(ids)):
        a = ids[i]
        for j in range(len(ids)):
            z = ids[j]
            if not eligible[a, z] or worst[i, j, 0] < -1e4:
                for k in range(tot.shape[2]):
                    # 即使所有情景均不够笔数，最差项也不能留下初始正哨兵。
                    tot[i, j, k] = -1e6
                    worst[i, j, k] = -1e6
                continue
            for k in range(tot.shape[2]):
                g = vals[a, z, k, 0] - ref
                tot[i, j, k] += g
                worst[i, j, k] = min(g, worst[i, j, k])


@njit(cache=True, parallel=True)
def extremes(vals, ids):
    # 只供展示单点上界，选择阶段还会另外要求通过成交笔数下限。
    out = np.empty((len(ids), 4, 4))
    for i in prange(len(ids)):
        a = ids[i]
        for h0 in range(4):
            out[i, h0, 0] = -1e6
        for j in range(i + 1, len(ids)):
            c = ids[j]
            for k in range(vals.shape[2]):
                for f in range(4):
                    z = vals[a, c, k, f] * (-1.0 if f == 2 else 1.0)
                    if z > out[i, f, 0]:
                        out[i, f, 0] = z
                        out[i, f, 1] = i
                        out[i, f, 2] = j
                        out[i, f, 3] = k
    return out


@njit(cache=True, parallel=True)
def smooth(x, neighbors):
    # x 两侧对称，左右互换时资金比例反过来，近邻可直接读取另一侧。
    out = np.full_like(x, -1e6)
    for h0 in prange(len(x)):
        i = h0 // 2 if h0 % 2 == 0 else len(x) - 1 - h0 // 2
        for j in range(i + 1, len(x)):
            for k in range(x.shape[2]):
                if x[i, j, k] < -1000:
                    continue
                a = x[i, j, k]
                count = 1
                for e in neighbors[i]:
                    if e >= 0 and x[e, j, k] > -1000:
                        count += 1
                        a += x[e, j, k]
                for e in neighbors[j]:
                    if e >= 0 and x[i, e, k] > -1000:
                        count += 1
                        a += x[i, e, k]
                if k >= 1 and x[i, j, k - 1] > -1000:
                    a += x[i, j, k - 1]
                    count += 1
                if k + 1 < x.shape[2] and x[i, j, k + 1] > -1000:
                    a += x[i, j, k + 1]
                    count += 1
                out[i, j, k] = a / count
    return out


def top(x, mask=None):
    if mask is not None:
        # mask 只按交易路径定义。线性搜索不改变有效邻域。
        i, j = np.nonzero(np.triu(mask, 1))
        if not len(i):
            return None
        a, b0 = np.unravel_index(np.argmax(x[i, j]), (len(i), x.shape[2]))
        result = int(i[a]), int(j[a]), int(b0)
    else:
        result = tuple(map(int, np.unravel_index(x.argmax(), x.shape)))
    return result if x[result] > -1000 else None


def fingerprint(*arr):
    d = sha256()
    for x in arr:
        d.update(np.ascontiguousarray(x))
    return d.hexdigest()


def types(x0, names, n):
    for a, c in product(range(len(names)), repeat=2):
        if a > c:
            continue
        sx = slice(n * a, n * (a + 1))
        sy = slice(n * c, n * (c + 1))
        yield names[a] + names[c], (a * n, c * n), x0[sx, sy]


def keep(row, ix, rules, names, width, desc):
    i, j, k = ix
    return dict(
        **row,
        kind=desc,
        left=i,
        right=j,
        part=k,
        share=b.SHARES[k],
        family=names[i // width] + names[j // width],
        **{
            mark + lab: v
            for mark, index in (("l_", i), ("r_", j))
            for lab, v in zip(b.Rule._fields[:7], rules[index][:7], strict=True)
        },
    )


def scenario(t, book, s, mode, summary_log, label, base):
    start = monotonic()
    a, ids, month = h.pool(t, book, s, mode)
    n = len(t.day) - s
    out, distinct, enough = h.pairs(a, month, n, b.SHARES)
    ref = out[ids[base], ids[base], 4, 0]
    assert np.isfinite(out).all()
    chk = fingerprint(out, ids, distinct, enough)
    summary_log.append(
        dict(
            window=label,
            mode=mode,
            first=t.day[s],
            last=t.day[-1],
            days=n,
            unique=len(a),
            locations=len(book) * (len(book) - 1) // 2 * len(b.SHARES),
            distinct=int(np.triu(distinct[ids[:, None], ids[None, :]], 1).sum()),
            active=len(month),
            base=ref,
            sha256=chk,
        )
    )
    print(label, mode, len(a), round(monotonic() - start, 2), flush=True)
    return out, distinct, enough, ids, ref


def choose(
    t,
    book,
    window,
    base,
    neighbors,
    rules,
    names,
    width,
    rows,
    log,
    stats,
    agg=None,
    passes=b.MODES,
):
    cut, s = b.train(t, window)
    total = np.zeros((len(book), len(book), len(b.SHARES)))
    low = np.full_like(total, 1e6)
    diverse = None
    peaks = []
    for mode in passes:
        vals, other, ok, ids, ref = scenario(cut, book, s, mode, log, window, base)
        update(total, low, ok, vals, ids, ref)
        if mode == "matched":
            diverse = other[ids[:, None], ids[None, :]]
            found = extremes(vals, ids)
            for f, k in enumerate(("peak_score", "peak_gain", "min_dd", "peak_sr")):
                ix = tuple(map(int, found[found[:, f, 0].argmax(), f, 1:]))
                peaks.append((k, ix))
        del vals
    total *= 0.4 / len(passes)
    total += low * 0.6
    del low
    assert np.isfinite(total).all()
    good = smooth(total, neighbors)

    def emit(ix, desc, z=good):
        if ix is not None:
            assert ix[0] < ix[1]
            rows.append(
                keep(
                    dict(
                        window=window,
                        center=total[ix],
                        near=z[ix],
                        diverse=bool(diverse[ix[:2]]),
                    ),
                    ix,
                    rules,
                    names,
                    width,
                    desc,
                )
            )

    emit(top(good), "balanced")
    emit(top(good, diverse), "diverse")
    emit(top(total, np.ones(diverse.shape, bool)), "center")
    for name, ix in peaks:
        emit(ix, name)
    for family, (a, c), part in types(good, names, width):
        z = top(part)
        if z is None:
            continue
        i, j, k = z
        emit((a + i, c + j, k), "group_" + family)
        v = part[part > -1000]
        stats.append(
            dict(
                window=window,
                family=family,
                eligible=len(v),
                positive=(v > 1e-11).sum(),
                low=v.min(),
                p05=np.quantile(v, 0.05),
                median=np.median(v),
                p95=np.quantile(v, 0.95),
                high=v.max(),
            )
        )
    # 外部窗口仅作重叠区间的描述；跨期选择不用于已截断训练。
    if window == "reg":
        emit(top(good[:, :, 4:5])[:2] + (4,), "half")
        agg = good
    elif window in ("long", "recent") and agg is not None:
        np.minimum(agg, good, out=agg)
        if window == "recent":
            emit(top(agg), "spanning", agg)
    return agg


def search(a, q):
    rules = b.design(q)
    names = b.FRONT
    base = b.identity("W", q)
    nb = neighborhood(tuple(map(len, TICKS)), len(names))
    assert nb.shape == (len(rules), 12)
    t, book = b.block(a, rules)
    rows, log, stats = [], [], []
    agg = None
    for window in b.WINDOWS:
        agg = choose(
            t, book, window, base, nb, rules, names, b.N, rows, log, stats, agg
        )
    return dict(
        picks=pd.DataFrame(rows),
        sweep=pd.DataFrame(log),
        distribution=pd.DataFrame(stats),
    )


def from_row(r, rules):
    return b.get_pair((r.left, r.right, r.part), rules)


def choices(picks, q):
    rules = b.design(q)
    opts = b.fixed(q)
    for r in picks[picks.window.eq("reg") | picks.kind.eq("spanning")].itertuples():
        opts[r.kind] = from_row(r, rules)
    for kind in ("balanced", "diverse", "group_WK", "group_WG", "group_KG"):
        seq = {
            r.window: from_row(r, rules)
            for r in picks[
                picks.kind.eq(kind) & picks.window.isin(b.EFFECTIVE)
            ].itertuples()
        }
        if seq.keys() == b.EFFECTIVE.keys():
            opts["rolling_" + kind] = b.rolling(seq)
            opts["frozen_" + kind] = b.rolling(seq, True)
    return opts

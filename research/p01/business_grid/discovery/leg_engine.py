"""在固定市场开关下分别压缩两种规则。仅共享同一段内成交相同的回放计算。"""

import numpy as np
from numba import njit, prange
from . import bank, gate_pairs as gp, pair_cross as pc, rank_train as tr
from ..settings import require


def legs(mask, plans):
    p, s = plans
    require(
        p.shape == s.shape
        and len(mask) == p.shape[1]
        and len(p) < 32767
        and p.min() >= -1
        and p.max() < 32767
        and s.max() < 32767,
        "合约索引错误",
    )
    key = np.where(mask[None, :] & (s >= 0), s.astype(np.int32) * 32768 + p, -1)
    packed = np.ascontiguousarray(key).view(np.dtype((np.void, 4 * len(mask)))).ravel()
    _, idx, inv = np.unique(packed, return_index=True, return_inverse=True)
    inv = inv.ravel()
    require(np.array_equal(key[idx][inv], key), "成交压缩有误")
    return idx, inv.astype(np.int32)


@njit(cache=True, parallel=True)
def replay(on, off, sold, data, start, end, out):
    offset = len(on)
    for a in prange(len(on)):
        for b in range(len(off)):
            for h in range(len(start)):
                t = start[h]
                eq = peak = 1.0
                n = w = 0
                dd = 0.0
                while t + 1 < end and eq > 0:
                    u, v = on[a, t], off[b, t]
                    day = min(u, v)
                    if day + 1 >= end:
                        break
                    i = np.int64(a) if u < v else b + offset
                    record = data[i, day]
                    dd = max(dd, record[3], 1.0 - eq * record[1] / peak)
                    peak = max(peak, eq * record[2])
                    eq *= record[0]
                    n += int(record[4])
                    w += int(record[5])
                    t = sold[i, day]
                out[h, a, b]["n"] = n
                out[h, a, b]["w"] = w
                out[h, a, b]["equity"] = eq
                out[h, a, b]["dd"] = dd


def verify(prices, yes, no, mask, starts, stop, keys, mapping, output):
    ax, bx = keys.T
    path = np.where(mask, ax[:, None], bx[:, None] + len(yes[0])).astype(np.int32)
    money = (*[np.concatenate(legs) for legs in zip(yes, no, strict=True)], *prices)
    for k, start in enumerate(starts):
        automatic = output[k, mapping[0][ax], mapping[1][bx]]
        direct = tr.simulate(path, np.ones_like(path, bool), *money, start, stop)
        ref = bank.observe(*direct, 0, stop - start)
        require(
            np.allclose(
                np.column_stack([automatic[c] for c in pc.DTYPE.names]),
                ref,
                rtol=1e-10,
                atol=1e-10,
            ),
            "双侧交易复核失败",
        )
    return len(ax) * len(starts)


def grid(yes, no, mask, starts, stop, prices, checks=None):
    require(
        mask.dtype == bool
        and len(mask) == len(prices[0])
        and (starts < stop).all()
        and stop <= len(mask),
        "时钟不符",
    )
    ia, ma = legs(mask, yes)
    ib, mb = legs(~mask, no)
    pa, sa = yes
    pb, sb = no
    # 以真实收盘提案选出一侧，开盘受阻时不会使用另一侧。
    sold = np.concatenate([sa[ia], sb[ib]])
    picks = np.concatenate([pa[ia], pb[ib]])
    info = pc.marks((picks, sold, *prices), stop)
    on, off = gp.jumps(mask, np.arange(len(picks), dtype=np.int32), sold)
    values = np.empty((len(starts), len(ia), len(ib)), dtype=pc.DTYPE)
    replay(on[: len(ia)], off[len(ia) :], sold, info, starts, stop, values)
    require(
        (values["n"] >= values["w"]).all()
        and (values["w"] >= 0).all()
        and (values["equity"] >= 0).all()
        and np.isfinite(values["equity"]).all()
        and (values["dd"] >= 0).all()
        and (values["dd"] <= 1).all(),
        "配对统计异常",
    )
    count = (
        verify(prices, yes, no, mask, starts, stop, checks, (ma, mb), values)
        if checks is not None
        else 0
    )
    return values, ma, mb, count

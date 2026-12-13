"""每个角色、年龄和行情种类独立判定，按股票去重，所有候选在成交前固定。"""

from types import SimpleNamespace

import numpy as np
from numba import njit, prange

from . import pools
from .rules import AGE, MAX_PICK


@njit(cache=True)
def _paths(members, times, mark, delisted):
    # 群组在确认日收盘等额持有，成员固定。停牌延续盯市，退市归零。
    # 最长身份 250 日加有群组出口的持有期 120 日。
    size = 371
    paths = np.full((len(times), size), np.nan)
    for w in range(len(times)):
        t = times[w]
        count = 0
        for j in members[w]:
            if j < 0:
                break
            if np.isfinite(mark[t, j]) and not delisted[t, j]:
                count += 1
        if count == 0:
            continue
        for a in range(min(size, len(mark) - t)):
            value = 0.0
            for j in members[w]:
                if j < 0:
                    break
                if np.isfinite(mark[t, j]) and not delisted[t + a, j]:
                    value += mark[t + a, j] / mark[t, j]
            paths[w, a] = value / count
    return paths


def library(p, source, tables=None):
    w, r = pools.load(p, source) if tables is None else tables
    if (
        not np.array_equal(w.wave.to_numpy(), np.arange(len(w)))
        or not w.confirm_idx.is_monotonic_increasing
    ):
        raise ValueError("行情记录顺序无效")
    # 同日多波，最新写入者为角色数多、联动强、编号小者。
    r = r.assign(bits=r["mask"].map(int.bit_count)).sort_values(
        ["t", "bits", "corr", "wave", "j"],
        ascending=[True, True, True, False, True],
        kind="stable",
        ignore_index=True,
    )
    members = np.full((len(w), int(w.n.max())), -1, np.int32)
    for row in w.itertuples():
        members[row.wave, : row.n] = row.members
    times = w.confirm_idx.to_numpy(np.int32)
    paths = _paths(members, times, p.mark, p.delisted)
    ri = (
        r[["t", "j", "wave", "mask", "mode", "bits"]].to_numpy(np.int32).copy(order="C")
    )
    return SimpleNamespace(
        w=w,
        r=r,
        ri=ri,
        source=source,
        paths=paths,
        times=times,
        gain=r.gain.to_numpy(np.float32),
    )


@njit(cache=True)
def latest(rows, nd, size, wave, role):
    """最近一次符合该身份的记录。多角须在同一波同时成立，不能跨轮拼角色。"""
    last = np.full((nd, size), -1, np.int32)
    for k in range(len(rows)):
        t, j, _, mask, mode, bits = rows[k]
        if wave and mode != wave - 1:
            continue
        if 1 <= role <= 4 and (mask & (1 << (role - 1))) == 0:
            continue
        if role == 5 and bits < 2:
            continue
        if role == 6 and (mask & 3) != 3:
            continue
        if role == 7 and mask != 8:
            continue
        if role == 8 and not (mask & 3):
            continue
        if role == 10 and bits != 1:
            continue
        last[t, j] = k
    for i in range(1, nd):
        for j in range(size):
            if last[i, j] < 0:
                last[i, j] = last[i - 1, j]
    return last


@njit(cache=True)
def build_sparse(
    first, last, rows, start, end, role, eligible, invalid, flags, paths, r1
):
    nd, size = eligible.shape
    cap = (nd - first) * size
    ids = np.empty(cap, np.int32)
    cols = np.empty(cap, np.int32)
    bits = np.empty(cap, np.uint32)
    changes = np.empty(cap, np.float32)
    offsets = np.zeros(nd + 1, np.int32)
    n = 0
    for t in range(first, nd):
        for j in range(size):
            if not eligible[t, j]:
                continue
            row = last[t - start, j] if t >= start else -1
            age = t - rows[row, 0] if row >= 0 else 9999
            active = row >= 0 and age <= end and rows[row, 0] > invalid[t, j]
            if role == 9 or (role == 11 and not active):
                row = -1
            elif role == 11 or not active:
                continue
            marker = flags[t, j]
            group3 = -1e6
            if row >= 0 and age >= 3:
                w = rows[row, 2]
                if paths[w, age - 3] > 0:
                    group3 = paths[w, age] / paths[w, age - 3] - 1
                    if group3 >= 0.025 - 1e-10 and r1[t, j] <= 0.03:
                        marker |= 1 << 12
                    if group3 >= 0.015 - 1e-10 and 0 < r1[t, j] <= 0.04:
                        marker |= 1 << 19
                    if group3 <= -0.03 + 1e-10 and r1[t, j] > 0:
                        marker |= 1 << 23
            ids[n], cols[n], bits[n], changes[n] = row, j, marker, group3
            n += 1
        offsets[t + 1] = n
    return offsets, ids[:n], cols[:n], bits[:n], changes[:n]


def sparse(z, info, wave, role, age, last=None):
    if last is None:
        last = latest(info.ri, *z.eligible.shape, wave, role)
    return build_sparse(
        z.first,
        last,
        info.ri,
        *AGE[age],
        role,
        z.eligible,
        z.invalid,
        z.flags,
        info.paths,
        z.r1,
    )


@njit(cache=True, parallel=True)
def shortlist(spec, ranks, gains, offsets, ids, cols, bits, changes, limit=MAX_PICK):
    nd = len(offsets) - 1
    out = np.full((len(spec), nd, limit, 2), -1, np.int32)
    for b in prange(len(spec)):
        entry, rank = spec[b]
        key = 1 << entry
        scores = np.empty(limit, np.float64)
        for t in range(nd):
            count = 0
            for k in range(offsets[t], offsets[t + 1]):
                if not (bits[k] & key):
                    continue
                j, rec = cols[k], ids[k]
                score = ranks[rank, t, j]
                if rank == 7:
                    score = gains[rec] if rec >= 0 else 0.0
                elif rank == 8:
                    score = changes[k]
                if count == limit and score <= scores[limit - 1]:
                    continue
                pos = min(count, limit - 1)
                while pos > 0 and scores[pos - 1] < score:
                    scores[pos] = scores[pos - 1]
                    out[b, t, pos, 0] = out[b, t, pos - 1, 0]
                    out[b, t, pos, 1] = out[b, t, pos - 1, 1]
                    pos -= 1
                scores[pos] = score
                out[b, t, pos, 0], out[b, t, pos, 1] = j, rec
                count = min(count + 1, limit)
    return out


def book(z, info, rule, limit=MAX_PICK):
    candidates = sparse(z, info, rule.wave, rule.role, rule.age)
    return shortlist(
        np.array([[rule.entry, rule.rank]], np.int32),
        z.rank,
        info.gain,
        *candidates,
        limit,
    )[0]

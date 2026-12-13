"""由过去的成分、价格和成交额识别行情。在确认后的收盘记录角色，不回填行情起点。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
from numba import njit

from .common import EVENT
from .members import SOURCES

# 事件种类、组、行情起点、峰值或动量终点、确认日、股、角色位、120日再现标志。
CLAIM_FIELDS = (
    "event",
    "group",
    "start",
    "peak",
    "confirmed",
    "stock",
    "bits",
    "repeat",
)
# 日股行只保留当晚已知字段。最后一列指向上表。
ROW_FIELDS = ("date", "stock", "group", "event", "age", "bits", "repeat", "claim")


@njit(cache=True)
def sector_curve(ret, prior, quotes, mask):
    """上个收盘所知等权成分。无报价成分暂按平价。缺口两侧的板块行情分开。"""
    n, m = mask.shape
    index = np.full(n, np.nan)
    eligible = np.zeros(n, np.int32)
    for i in range(n):
        k = 0
        active = 0
        change = 0.0
        for j in range(m):
            if mask[i, j] and prior[i, j] and np.isfinite(ret[i, j]):
                k += 1
                change += ret[i, j]
                active += int(quotes[i, j])
        eligible[i] = k
        if k >= 6 and active * 5 >= 4 * k and change > -k:
            index[i] = (
                index[i - 1] if i > 0 and np.isfinite(index[i - 1]) else 1.0
            ) * (1 + change / k)
    return index, eligible


def episodes(index, market):
    """返回 (模式、起点、峰值或终点、可用日)。每种模式单独计间隔。"""
    for kind, (days, rise, excess, spacing) in enumerate(
        ((3, 0.05, 0.02, 5), (10, 0.08, 0.03, 10), (30, 0.15, 0.04, 30))
    ):
        gap = np.cumsum(~np.isfinite(index))
        gain = index[days:] / index[:-days] - 1
        relative = gain - (market[days:] / market[:-days] - 1)
        good = (
            (gap[days:] == gap[:-days])
            & (gain >= rise - 1e-12)
            & (relative >= excess - 1e-12)
        )
        last = -spacing
        for anchor in np.flatnonzero(good):
            t = int(anchor + days)
            if t - last >= spacing:
                yield kind, int(anchor), t, t
                last = t
    low = peak = -1
    active = False
    for d, v in enumerate(index):
        if not np.isfinite(v):
            low = peak = -1
            active = False
            continue
        if low < 0 or (not active and v <= index[low]):
            low = peak = d
            continue
        if v > index[peak]:
            peak = d
        if not active and index[peak] >= 1.12 * index[low] - 1e-12:
            active = True
        if active and v <= 0.95 * index[peak] + 1e-12:
            if peak - low >= 3:
                yield 3, low, peak, d
            # 回撤确认才结束这一段，下一段不使用上一段内的事后最低点。
            low = peak = d
            active = False


def assign_roles(prices, amounts, sector, cols):
    """连续在册股票的相对表现。四次各自打分，任一角色都不剔除先前获选者。"""
    if len(cols) < 6:
        return {}
    gain = prices[-1] / prices[0] - 1
    move = sector[-1] / sector[0] - 1
    if not (np.isfinite(move) and move > 0):
        return {}
    result = {}

    def choose(bit, test, metric):
        good = np.flatnonzero(test & np.isfinite(metric))
        if len(good):
            # cols 为全市场代码升序。等分取较小的证券代码。
            j = int(cols[good[np.argmax(np.round(metric[good], 12))]])
            result[j] = result.get(j, 0) | bit

    choose(1, gain > 1e-12, gain)
    choose(2, gain >= move / 2 - 1e-12, amounts[1:].mean(axis=0))
    excess = prices[1:] / prices[:-1] - (sector[1:] / sector[:-1])[:, None]
    choose(4, gain >= move / 2 - 1e-12, (np.maximum(excess, 0.0) ** 2).sum(axis=0))
    split = max(1, 2 * (len(prices) - 1) // 3)
    slow = prices[split] / prices[0] <= sector[split] / sector[0] + 1e-12
    catchup = prices[-1] / prices[split] - sector[-1] / sector[split]
    choose(8, slow & (gain >= move / 2 - 1e-12) & (catchup > 1e-12), catchup)
    return result


def sector_inputs(p, group):
    s, j = group.start, group.cols
    if s <= 0:
        raise ValueError("分类不得使用未来观测")
    prior = p.suitable[s - 1 : -1, j] & np.isfinite(p.mark[s - 1 : -1, j])
    index, count = sector_curve(
        p.ret[s:, j], prior, np.isfinite(p.adj[s:, j]), group.mask
    )
    return index, count


def group_rows(p, group, idx, group_id, claims, stats):
    """按确认日从早到晚更新单股身份，遇到资格或行业中断清零，停牌期间不发信号。"""
    start, jj = group.start, group.cols
    eligible = group.mask & p.suitable[start:, jj]
    usable = eligible & np.isfinite(p.adj[start:, jj])
    lookup = {int(j): k for k, j in enumerate(jj)}
    pieces = []
    by_stock = defaultdict(list)
    for event, a, b, t in episodes(idx, p.market[start:]):
        stats[event]["episodes"] += 1
        # 动量段的首日是可比基准。段内有缺报价者不参加本次角色评选。
        fine = np.all(usable[a : b + 1], axis=0)
        if fine.sum() < 6:
            stats[event]["too_few"] += 1
            continue
        cols = jj[fine]
        role = assign_roles(
            p.adj[start + a : start + b + 1, cols],
            p.amount[start + a : start + b + 1, cols],
            idx[a : b + 1],
            cols,
        )
        for j, bits in role.items():
            local = lookup[j]
            if not eligible[b : t + 1, local].all():
                continue
            history = by_stock[event, j]
            repeated = bool(
                history
                and t - history[-1][0] < 120
                and eligible[history[-1][0] : t + 1, local].all()
            )
            cid = len(claims)
            claims.append(
                (
                    event,
                    group_id,
                    start + a,
                    start + b,
                    start + t,
                    j,
                    bits,
                    int(repeated),
                )
            )
            history.append((t, cid, bits, repeated))
            stats[event]["claims"] += 1
            stats[event]["multi"] += int(bits.bit_count() > 1)
    for (ev, j), history in by_stock.items():
        k = lookup[j]
        for i, (t, cid, bits, repeat) in enumerate(history):
            # 下一次获选当天开始使用新身份。此前各日与删掉所有未来行时一致。
            until = history[i + 1][0] if i + 1 < len(history) else len(idx)
            end = min(t + 251, until)
            active = np.logical_and.accumulate(eligible[t:end, k])
            ready = active & usable[t:end, k] & np.isfinite(idx[t:end])
            age = np.flatnonzero(ready)
            if not len(age):
                continue
            part = np.empty((len(age), 8), np.int32)
            part[:] = (0, j, group_id, ev, 0, bits, int(repeat), cid)
            part[:, 0] = start + t + age
            part[:, 4] = age
            pieces.append(part)
    return pieces


def delayed(group, extra_lag):
    """额外迟收分类的压力测试。只右移成员，不平移行情、信号或证券资格。"""
    if extra_lag < 0:
        raise ValueError("不能提前取成员")
    if not extra_lag:
        return group
    from .members import Group

    return Group(
        group.code,
        group.name,
        group.start + extra_lag,
        group.cols,
        group.mask[:-extra_lag],
    )


def build_pool(p, source, *, extra_lag=0):
    sources = {}
    kind = [dict(label=s, episodes=0, too_few=0, claims=0, multi=0) for s in EVENT]
    labels = []
    indices = []
    rows = []
    claims = []
    group_stats = []
    for raw in SOURCES[source](p, sources):
        group = delayed(raw, extra_lag)
        if group.start >= len(p.days):
            continue
        idx, count = sector_inputs(p, group)
        if not np.isfinite(idx).any():
            continue
        g = len(labels)
        labels.append((group.code, group.name))
        full = np.full(len(p.days), np.nan)
        full[group.start :] = idx
        indices.append(full)
        rows.extend(group_rows(p, group, idx, g, claims, kind))
        group_stats.append((group.code, int(np.isfinite(idx).sum()), int(count.max())))
    if not labels:
        raise ValueError("没有可识别板块")
    rec = np.concatenate(rows) if rows else np.empty((0, 8), np.int32)
    if len(rec):
        rec = rec[np.lexsort((rec[:, 2], rec[:, 1], rec[:, 0], rec[:, 3]))]
    return (
        rec,
        np.asarray(claims, dtype=np.int32).reshape(-1, 8),
        np.array(indices).T.copy(),
        dict(
            inputs=sources, groups=labels, stats=group_stats, kinds=kind, rows=len(rec)
        ),
    )

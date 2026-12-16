"""单仓路径的等价压缩。路径只在决策全部固定后合并，收盘峰谷逐日计入。"""

from time import perf_counter

import numpy as np
import pandas as pd
from numba import njit, prange

from . import events
from .settings import SIDE, require


def unique_rows(blocks):
    """按完整字节比较，保留所有原始坐标到代表行的映射。"""
    lookup = {}
    representatives = []
    inverse = []
    for block in blocks:
        offset = len(inverse)
        for i, row in enumerate(block):
            key = row.tobytes()
            uid = lookup.setdefault(key, len(lookup))
            if uid == len(representatives):
                representatives.append(offset + i)
            inverse.append(uid)
    matrix = np.frombuffer(b"".join(lookup), dtype=block.dtype).reshape(
        len(lookup), block.shape[1]
    )
    return matrix, np.asarray(representatives, np.int32), np.asarray(inverse, np.int32)


@njit(cache=True, parallel=True)
def end_dates(sells, eids, exits):
    result = np.empty((len(sells), len(eids)), np.int16)
    for h in prange(len(sells)):
        for k in range(len(eids)):
            result[h, k] = events.first_exit(sells[h], eids[k], *exits)[1]
    return result


@njit(cache=True)
def curve(eid, d, signals, mark, aopen, side, stop, cuts):
    """返回相对买入前资产的交易内最高、最低和有序最大回撤，包含卖出日现金。"""
    t, j = signals[eid // 3]
    enter = t + 1 + eid % 3
    units = side / aopen[enter, j]
    lo = hi = nav = 1.0
    dd = 0.0
    tr = mid = 1.0
    for u in range(enter, min(d + 1, stop)):
        nav = units * (aopen[u, j] * side if u == d else mark[u, j])
        if not np.isfinite(nav) or nav <= 0:
            raise ValueError("无效的盯市净值")
        lo = min(lo, nav)
        hi = max(hi, nav)
        dd = max(dd, 1 - nav / hi)
        if u <= cuts[0]:
            tr = nav
        if u <= cuts[1]:
            mid = nav
    return nav, lo, hi, dd, tr, mid


@njit(cache=True)
def table(dates, eids, signals, mark, aopen, side, stop, cuts, begin):
    # 每个实际可达的 (候选、入场延迟、卖出日) 只构建一条曲线。
    ids = np.empty(dates.shape, np.int32)
    results = []
    for h in range(len(eids)):
        seen = np.full(stop + 1, -1, np.int32)
        for j in range(dates.shape[1]):
            d = dates[h, j]
            if seen[d] < 0:
                seen[d] = len(results)
                results.append(
                    curve(eids[h], d, signals, mark, aopen, side, stop, cuts)
                )
            ids[h, j] = seen[d]
    return ids, np.array(results)


@njit(cache=True)
def metrics(nxt, dates, ids, curve_values, sell, begin, stop, cuts):
    cash = peak = 1.0
    tr = mid = -1.0
    dd = 0.0
    i = nxt[0]
    closed = wins = early = positive = year25 = win25 = 0.0
    while i >= 0:
        end = dates[i, sell]
        row = ids[i, sell]
        nav, lo, hi, draw, train, screen = curve_values[row]
        dd = max(dd, draw, 1 - cash * lo / peak)
        peak = max(peak, cash * hi)
        if end > cuts[0] and tr < 0:
            # 首笔跨段时仅取分界日盯市，不提前计入卖出。
            tr = cash * train
        if end > cuts[1] and mid < 0:
            mid = cash * screen
        if end < stop:
            win = int(nav > 1 + 1e-12)
            closed += 1
            wins += win
            if end <= cuts[0]:
                early += 1
                positive += win
            elif end <= cuts[1]:
                year25 += 1
                win25 += win
        cash *= nav
        i = nxt[end - begin]
    return (
        cash,
        dd,
        cash if tr < 0 else tr,
        cash if mid < 0 else mid,
        closed,
        wins,
        early,
        positive,
        year25,
        win25,
    )


@njit(cache=True, parallel=True)
def batch(nxts, dates, ids, curve_values, begin, stop, cuts):
    data = np.empty((len(nxts), dates.shape[1], 10), np.float64)
    for k in prange(len(nxts)):
        for h in range(dates.shape[1]):
            values = metrics(nxts[k], dates, ids, curve_values, h, begin, stop, cuts)
            for z in range(10):
                data[k, h, z] = values[z]
    return data


def compress(x, buys, sells, side=SIDE):
    a = x.a
    tic = perf_counter()
    paths, bidx, binv = unique_rows(
        events.paths(buys[i : i + 8192], x.buy_args, a.begin)
        for i in range(0, len(buys), 8192)
    )
    eids = np.unique(paths)
    require(eids[0] == -1, "末日不能下新单")
    eids = eids[1:]
    require(len(eids) > 0, "无成交")
    print(
        "paths",
        len(paths),
        "fills",
        len(eids),
        round(perf_counter() - tic, 2),
        flush=True,
    )
    all_dates = end_dates(sells, eids, events.exit_args(x))
    require(np.min(all_dates) >= 0, "退出观察不足，禁止截尾")
    dates, sidx, sinv = unique_rows([all_dates])
    dates = np.ascontiguousarray(dates.T)
    uint = np.full(3 * len(x.df) + 1, -1, np.int32)
    uint[eids] = np.arange(len(eids), dtype=np.int32)
    choices = uint[paths]
    ids, curves = table(
        dates, eids, x.signals, a.p.mark, a.p.aopen, side, a.stop, a.cuts, a.begin
    )
    print(
        "exit patterns",
        len(sidx),
        "marks",
        len(curves),
        "pairs",
        len(bidx) * len(sidx),
        round(perf_counter() - tic, 2),
        flush=True,
    )
    return (
        (choices, dates, ids, curves, a.begin, a.stop, a.cuts),
        bidx,
        binv,
        sidx,
        sinv,
    )


FIELDS = (
    "equity",
    "dd",
    "train",
    "screen",
    "n",
    "w",
    "n_train",
    "w_train",
    "n25",
    "w25",
)


def frame(data, bidx, sidx):
    flat = data.reshape(-1, len(FIELDS))
    df = pd.DataFrame(
        {
            c: flat[:, j] if j < 4 else flat[:, j].astype(np.int16)
            for j, c in enumerate(FIELDS)
        }
    )
    df["buy_id"] = np.repeat(bidx, len(sidx))
    df["sell_id"] = np.tile(sidx, len(bidx))
    return df

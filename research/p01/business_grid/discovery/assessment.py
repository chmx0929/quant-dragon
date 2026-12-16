"""技术入口与模型共用的目标函数及独立主机复算。所有年份独立截断。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
from numba import njit
from .common import ROOT
from . import metrics, tradepack, recipes
from ..settings import require, SIDE

OBJECTIVES = (
    "steady22",
    "steady23",
    "steady24",
    "steady25",
    "steady",
    "return24",
    "return25",
    "risk24",
    "full",
    "limited",
    "dominant",
    "late",
    "confirm24",
    "confirm25",
)
COUNTS = ("active", "outperform", "limited", "dominant", "late", "lost", "evaluated")


def control(pool, model=False):
    def read(name):
        frame = pd.read_parquet(ROOT / f"fixed/{name}.parquet")
        return frame[
            (frame.algo == "online")
            & (frame["pool"] == pool)
            & (frame.book == "base")
            & (frame.market == "full")
        ].reset_index(drop=True)

    daily, orders = read("accounts"), read("orders")
    require(len(daily) == 1192 and daily.day.is_monotonic_increasing, "基准对不上")
    start = "20230101" if model else "20220104"
    v = metrics.split(daily, orders)
    ref = metrics.period(daily, orders, start)
    base = np.array(
        [
            ref["equity"],
            ref["dd"],
            ref["win"],
            v["2025_equity"],
            v["2026_equity"],
            v["late_dd"],
        ]
    )
    return SimpleNamespace(daily=daily, orders=orders, early=v, ref=ref, vector=base)


@njit(cache=True)
def partial(events, ids, sale, opening, mark, begin, stop, cut, side):
    # 每个跨训练边界的退出单独保留后半段净值，按界点收盘价分母。
    seq = np.full(len(sale), -1, np.int32)
    end = 0
    for e in range(len(events)):
        if events[e, 0] >= cut + begin:
            break
        for idx in ids[e]:
            if sale[idx] > cut and seq[idx] < 0:
                seq[idx] = end
                end += 1
    curves = np.ones((max(1, end), 4), np.float64)
    for e in range(len(events)):
        if events[e, 0] >= cut + begin:
            break
        j = events[e, 1]
        for idx in ids[e]:
            if seq[idx] < 0:
                continue
            k = seq[idx]
            # 标记已处理，不利用价格相等去重。
            seq[idx] = -k - 2
            out = sale[idx] + begin
            entry = mark[cut + begin, j]
            final = low = high = 1.0
            dd = 0.0
            for d in range(cut + begin + 1, min(stop, out + 1)):
                final = (opening[d, j] * side if d == out else mark[d, j]) / entry
                low = min(low, final)
                high = max(high, final)
                dd = max(dd, 1 - final / high)
            curves[k, :] = final, low, high, dd
    return (-seq - 2).astype(np.int32), curves


def inputs(b, model):
    a = b.a
    cal, gate = recipes.markets(a.market)
    lookup, suffix = partial(
        b.events,
        b.ids,
        b.sale,
        b.book.settled.opening,
        b.book.settled.mark,
        a.begin,
        a.stop,
        b.cuts[2],
        SIDE,
    )
    require(np.isfinite(suffix).all(), "跨期估值缺失")
    start = b.events[:, 0] - a.begin
    ctrl = control(b.scope, model)
    data = (
        b.ids,
        b.sale,
        b.curves,
        b.marks,
        b.cuts,
        np.ascontiguousarray(start),
        lookup,
        suffix,
        ctrl.vector,
        int(model),
    )
    return SimpleNamespace(
        b=b,
        cal=cal,
        gate=np.ascontiguousarray(gate),
        data=data,
        control=ctrl,
        model=model,
        n=len(start),
    )


@njit(cache=True)
def ordered(a, b, c, x):
    if x > a:
        return x, a, b
    if x > b:
        return a, x, b
    return a, b, max(c, x)


@njit(cache=True)
def evaluate(future, sell, params):
    ids, sale, curves, marks, cuts, when, lookup, rest, ref, first = params
    money = peak = year = 1.0
    small = 1.0e20
    dd = 0.0
    n = w = y = before = 0
    A = B = C = 1.0
    a = b = c = 1.0
    quality = np.full(14, -1.0, np.float64)
    recent = top = 1.0
    late = 0.0
    last = 0
    fewest = 100000
    e = future[0]
    while y < 5:
        idx = ids[e, sell] if e >= 0 else -1
        d = sale[idx] if e >= 0 else len(future)
        until = cuts[y] if y < 4 else len(future) - 1
        if d > until:
            eq = money
            loss = dd
            if e >= 0 and when[e] < until:
                now = marks[e]
                eq = money * now[0]
                loss = max(dd, now[3], 1 - money * now[1] / peak)
            change = eq / year if year > 0 else 0.0
            if y >= first:
                fewest = min(n - before, fewest)
                small = min(small, change)
                if n >= 12 * (1 + y - first) and fewest >= 4:
                    quality[y] = (
                        eq
                        / (A * B * C)
                        * small
                        * small
                        * (1 - loss)
                        * (1 - loss)
                        * (1 - loss)
                    )
                    if y == 2 or y == 3:
                        quality[y + 3] = eq
                        if small >= 0.95 and change >= 1.05:
                            quality[y + 10] = quality[y]
                        if y == 2 and loss <= 0.25:
                            quality[7] = eq
            if y == 2:
                last = n
            if y == 3:
                annual = change
            before = n
            year = eq
            y += 1
            if y == 5:
                final = eq
                money = eq
                break
            continue
        cur = curves[idx]
        if d > cuts[2]:
            tail = rest[lookup[idx]] if when[e] < cuts[2] else cur
            late = max(late, tail[3], 1 - recent * tail[1] / top)
            top = max(top, recent * tail[2])
            recent *= tail[0]
            if d < len(future) - 1:
                a, b, c = ordered(a, b, c, tail[0])
        dd = max(dd, cur[3], 1 - money * cur[1] / peak)
        peak = max(peak, money * cur[2])
        money *= cur[0]
        if d < len(future) - 1:
            n += 1
            w += int(cur[0] > 1.0)
            A, B, C = ordered(A, B, C, cur[0])
        e = future[d] if money > 0 else -1
    quality[8] = final
    if n >= 15 * (5 - first):
        if dd <= 0.20:
            quality[9] = final
        if final > ref[0] and dd <= ref[1] + 1.0e-12 and w / n >= ref[2] - 1.0e-12:
            quality[10] = final
    if (
        annual > ref[3]
        and change > ref[4]
        and late <= ref[5] + 1.0e-12
        and n - last >= 30
        and recent / (a * b * c) > 1
    ):
        quality[11] = recent
    stats = np.array(
        [
            n > 0,
            final > ref[0],
            quality[9] >= 0,
            quality[10] >= 0,
            quality[11] >= 0,
            final == 0,
            True,
        ],
        np.int32,
    )
    return quality, stats


@njit(cache=True)
def winner(row, gate, limit, level, data):
    future = tradepack.next_entries(row, level, gate, limit)
    top = np.full(14, -1.0, np.float64)
    picks = np.full(14, -1, np.int32)
    counts = np.zeros(7, np.int32)
    for s in range(data[0].shape[1]):
        score, stat = evaluate(future, s, data)
        counts += stat
        for i in range(len(top)):
            if score[i] > top[i]:
                picks[i] = s
                top[i] = score[i]
    return top, picks, counts

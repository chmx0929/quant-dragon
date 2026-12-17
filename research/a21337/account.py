"""信号日后才读成交、未来收盘及次日卖出许可。持仓期锁定入场群。"""

import argparse
import time
import numpy as np
import pandas as pd
from numba import njit, prange, set_num_threads

from .common import TAGS, folder, load, save
from .rules import EXITS, CAPS


@njit(cache=True)
def peer_path(t, j, members, feat, valid, st):
    # 仅入场时确定的其他成员。未知报价不计票，整群不足两只时不触发群卖点。
    out = np.zeros((10, 2), np.bool_)
    for h in range(min(10, st - t - 1)):
        d = t + h + 1
        n, n3, up, s, r = 0, 0, 0, 0.0, 0.0
        for k in members[t, j]:
            if k < 0:
                break
            if valid[d, k]:
                n += 1
                s += feat[d, k, 0]
                up += int(feat[d, k, 0] > 0)
                if np.isfinite(feat[d, k, 1]):
                    n3 += 1
                    r += feat[d, k, 1]
        out[h, 0] = n >= 2 and s < -0.5 * n and 2 * up < n
        out[h, 1] = n3 >= 2 and r < -1.0 * n3 and 2 * up < n
    return out


@njit(cache=True, parallel=True)
def liquidation(et, ej, members, feat, valid, gap, opening, mark, offers, broad, spec):
    size, st = len(et), len(feat)
    sold = np.full((size, len(spec)), st, np.int16)
    for i in prange(size):
        t, j = et[i], ej[i]
        ent = t + 1
        if ent >= st or gap[ent, j] >= 1100.0:
            continue
        cost = opening[ent, j]
        path = peer_path(t, j, members, feat, valid, st)
        first = np.full(5, 11, np.int16)
        take = np.full(3, 11, np.int16)
        stop = np.full(3, 11, np.int16)
        trailing = np.full(3, 11, np.int16)
        high = cost
        for h in range(1, min(10, st - ent) + 1):
            d = ent + h - 1
            value = mark[d, j]
            high = max(high, value)
            pct = 100 * (value / cost - 1.0)
            fall = 100 * (1 - value / high)
            if path[h - 1, 0]:
                first[1] = min(first[1], h)
            if feat[d, j, 12] < 0:
                first[2] = min(first[2], h)
            if path[h - 1, 1]:
                first[3] = min(first[3], h)
            if broad[d] < -1.5 or feat[d, j, 0] < -5.0:
                first[4] = min(first[4], h)
            if pct >= 5.0 - 1.0e-9:
                take[1] = min(take[1], h)
            if pct >= 10.0 - 1.0e-9:
                take[2] = min(take[2], h)
            if pct <= -5.0 + 1.0e-9:
                stop[1] = min(stop[1], h)
            if pct <= -8.0 + 1.0e-9:
                stop[2] = min(stop[2], h)
            if fall >= 3.0 - 1.0e-9:
                trailing[1] = min(trailing[1], h)
            if fall >= 5.0 - 1.0e-9:
                trailing[2] = min(trailing[2], h)
        for k in range(len(spec)):
            h, tp, sl, tr, trail = spec[k]
            duration = min(
                h,
                first[tr],
                take[tp // 5],
                stop[(sl + 2) // 5],
                trailing[(trail + 1) // 3],
            )
            sold[i, k] = offers[min(st, ent + duration), j]
    return sold


def prepare(tag):
    et, ej = load(tag, "event_t"), load(tag, "event_j")
    x = load(tag, "features")
    gap = load(tag, "gap")
    m = pd.read_csv(folder(tag) / "market.csv")
    sold = liquidation(
        et,
        ej,
        load(tag, "members"),
        x,
        load(tag, "valid"),
        gap,
        load(tag, "opening"),
        load(tag, "mark"),
        load(tag, "offers"),
        m.e1.to_numpy(float),
        np.array(EXITS, np.int32),
    )
    entry_gap = np.full(len(et), np.inf)
    ok = et < len(m) - 1
    entry_gap[ok] = gap[et[ok] + 1, ej[ok]]
    assert np.all((sold > et[:, None] + 1) | (sold == len(m)))
    assert np.all(sold[entry_gap >= 1100] == len(m))
    save(tag, sold=sold, entry_gap=entry_gap)
    print(
        tag,
        "eligible events",
        len(et),
        "executable",
        (entry_gap < 1100).sum(),
        "non-execution",
        int((entry_gap >= 1100).sum()),
        "exit paths",
        sold.size,
        flush=True,
    )


@njit(cache=True, parallel=True)
def summaries(et, ej, gap, sold, opening, mark, end):
    # 标准化到买价。平仓前逐日收盘盯市，平仓日按开盘；截断处仍持仓只计最后收盘。
    n, k = sold.shape
    book = np.empty((n, k, 4), np.float64)
    for i in prange(n):
        buy, j = et[i] + 1, ej[i]
        if buy >= end or gap[i] >= 1100:
            continue
        price = opening[buy, j]
        for h in range(k):
            close = min(end, sold[i, h])
            high, low, dd, value = 1.0, 1.0, 0.0, 1.0
            for d in range(buy, min(end, close + 1)):
                value = (opening[d, j] if d == close else mark[d, j]) / price
                if not np.isfinite(value) or value < 0.0:
                    dd = 2.0
                    break
                high = max(high, value)
                low = min(low, value)
                dd = max(dd, 1.0 - value / high)
            book[i, h, 0] = value
            book[i, h, 1] = high
            book[i, h, 2] = low
            book[i, h, 3] = dd
    return book


@njit(cache=True, parallel=True)
def sweep(events, gates, caps, et, gap, sold, book, start, end, out):
    # 当晚只接受已经按 T 收盘选定的唯一证券。晨检失败跳过整张订单，无次选。
    nr = events.shape[0]
    ns = sold.shape[1]
    for r in prange(nr):
        possible = np.empty(end - start, np.int32)
        for g in range(len(gates)):
            cnt = 0
            for d in range(start, end - 1):
                e = events[r, d]
                if e >= 0 and gates[g, d] and gap[e] < 1100.0:
                    possible[cnt] = e
                    cnt += 1
            for c in range(len(caps)):
                free = np.zeros(ns, np.int32)
                n = np.zeros(ns, np.int32)
                w = np.zeros(ns, np.int32)
                eq = np.ones(ns)
                peak = np.ones(ns)
                dd = np.zeros(ns)
                for h in range(cnt):
                    e = possible[h]
                    if gap[e] >= caps[c]:
                        continue
                    t = et[e]
                    for s in range(ns):
                        if t < free[s] or eq[s] <= 0:
                            continue
                        free[s] = sold[e, s]
                        dd[s] = max(
                            dd[s], book[e, s, 3], 1.0 - eq[s] * book[e, s, 2] / peak[s]
                        )
                        peak[s] = max(peak[s], eq[s] * book[e, s, 1])
                        eq[s] *= book[e, s, 0]
                        if free[s] < end:
                            n[s] += 1
                            w[s] += int(book[e, s, 0] > 1.0)
                for s in range(ns):
                    out[r, g, c, s, 0] = eq[s]
                    out[r, g, c, s, 1] = dd[s]
                    out[r, g, c, s, 2] = n[s]
                    out[r, g, c, s, 3] = w[s]


def run(tag, name, until="", limit=0):
    tic = time.perf_counter()
    days = load(tag, "graph_days")
    end = len(days) if not until else int(days.searchsorted(until, side="right"))
    assert 0 < end <= len(days)
    et = load(tag, "event_t")
    ej = load(tag, "event_j")
    events = load(tag, "events")
    gates = load(tag, "gates")
    gap = load(tag, "entry_gap")
    sold = load(tag, "sold")
    if limit:
        events = events[:limit]
    book = summaries(et, ej, gap, sold, load(tag, "opening"), load(tag, "mark"), end)
    ix = (gap < 1100) & (et + 1 < end)
    assert not np.any(book[ix, :, 3] > 1.0)
    print(
        tag,
        name,
        "book ready",
        days[0],
        days[end - 1],
        round(time.perf_counter() - tic, 2),
        flush=True,
    )
    shape = (len(events), len(gates), len(CAPS), len(EXITS), 4)
    f = folder(tag) / (name + ".npy")
    path = f.with_suffix(".partial")
    out = np.lib.format.open_memmap(path, mode="w+", dtype="f4", shape=shape)
    for i in range(0, len(events), 384):
        sweep(
            events[i : i + 384],
            gates,
            np.array(CAPS),
            et,
            gap,
            sold,
            book,
            0,
            end,
            out[i : i + 384],
        )
        print(
            name,
            min(i + 384, len(events)),
            len(events),
            round(time.perf_counter() - tic, 2),
            flush=True,
        )
    out.flush()
    del out
    path.replace(f)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("steps", nargs="*", default=["prepare", "early", "train"])
    steps = cli.parse_args().steps
    set_num_threads(11)
    if "prepare" in steps:
        for tag in TAGS:
            prepare(tag)
    if "early" in steps:
        run("past", "early")
    if "train" in steps:
        run("recent", "train", "20241231")
    if "full" in steps:
        run("recent", "full")

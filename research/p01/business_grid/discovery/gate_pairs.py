"""校验可观测市场状态下的规则对。收盘决定状态，卖出只服从入场时的安排。"""

import argparse
from time import perf_counter


import numpy as np
import pandas as pd
from numba import njit, prange

from . import bank, blend_grid as bg, utility, gross
from .common import init, table, digest, dump
from ..settings import require


@njit(cache=True, parallel=True)
def jumps(enabled, ids, sold):
    n = len(ids)
    stop = sold.shape[1]
    hot = np.full((n, stop + 1), stop, np.int16)
    cold = hot.copy()
    for i in prange(n):
        selected = ids[i]
        if selected < 0:
            continue
        on = off = stop
        for t in range(stop - 1, -1, -1):
            if sold[selected, t] >= 0:
                if enabled[t]:
                    on = t
                else:
                    off = t
            hot[i, t] = on
            cold[i, t] = off
    return hot, cold


@njit(cache=True, parallel=True)
def boundaries(picks, sold, opening, mark, cuts):
    # 仅已成交且在截断日尚未退出的交易使用部分盯市。包括长期停牌。
    idx = np.full(sold.shape, -1, np.int32)
    row = 0
    for i in range(len(sold)):
        for d in range(sold.shape[1]):
            if sold[i, d] < 0:
                continue
            for cut in cuts[:-1]:
                if d + 1 < cut <= sold[i, d]:
                    idx[i, d] = row
                    row += 1
                    break
    rec = np.ones((row, len(cuts) - 1, 4), np.float64)
    for i in prange(len(sold)):
        for d in range(sold.shape[1]):
            k = idx[i, d]
            if k < 0:
                continue
            for y in range(len(cuts) - 1):
                limit = cuts[y]
                if d + 1 < limit <= sold[i, d]:
                    j = picks[i, d]
                    u = 1.0 / opening[d + 1, j]
                    peak = low = eq = 1.0
                    dd = 0.0
                    for t in range(d + 1, limit):
                        eq = mark[t, j] * u
                        peak = max(peak, eq)
                        low = min(low, eq)
                        dd = max(dd, 1.0 - eq / peak)
                    rec[k, y, 0] = eq
                    rec[k, y, 1] = low
                    rec[k, y, 2] = peak
                    rec[k, y, 3] = dd
    return idx, rec


@njit(cache=True, parallel=True)
def all_pairs(origin, finish, ids, on, off, cuts, sold, curves, idx, partial):
    # 只跳过已按原提案顺序判断、却无可执行买入的日子。不在同日用另一套首选递补。
    n = len(ids)
    out = np.full((len(cuts), finish - origin, n, 4), -1.0e9)
    for i in prange(origin, finish):
        for j in range(n):
            t = 0
            eq = high = 1.0
            dd = 0.0
            nt = win = 0
            for y in range(len(cuts)):
                end = cuts[y]
                left = eq
                loss = dd
                while eq > 0:
                    a = on[i, t]
                    b = off[j, t]
                    day = min(a, b)
                    if day + 1 >= end:
                        break
                    expert = ids[i] if a < b else ids[j]
                    leave = sold[expert, day]
                    if leave >= end:
                        key = idx[expert, day]
                        if key < 0:
                            # 期末未平仓已在完整交易曲线按最后收盘盯市。
                            v = curves[expert, day]
                        elif y < len(cuts) - 1:
                            v = partial[key, y]
                        else:
                            v = curves[expert, day]
                        left = eq * v[0]
                        loss = max(dd, v[3], 1.0 - eq * v[1] / high)
                        break
                    v = curves[expert, day]
                    dd = max(dd, v[3], 1.0 - eq * v[1] / high)
                    high = max(high, eq * v[2])
                    eq *= v[0]
                    nt += 1
                    win += int(v[0] > 1.0 + 1.0e-12)
                    t = leave
                    left = eq
                    loss = dd
                scores = utility.scores(left, nt, win, loss)
                for s in range(4):
                    out[y, i - origin, j, s] = np.rint(scores[s] * 1.0e8) * 1.0e-8
    return out


def select_ids(b, style):
    mode = b.book.kind
    keep = mode.ne("mix")
    if style == "tech":
        keep = mode.eq("lagged")
    elif style == "frozen":
        keep = mode.isin(["lagged", "locked"])
    elif style == "proof":
        keep = keep & b.book["mode"].eq("backed")
    elif style == "model":
        keep = mode.isin(["locked", "warm"])
    elif style != "all":
        raise ValueError(style)
    return np.r_[np.flatnonzero(keep), -1].astype(np.int32)


def periods(b):
    dates = b.dates
    years = np.unique(np.array([int(d[:4]) for d in dates]))
    cuts = np.array([b.stamp(str(y + 1) + "0101") for y in years], np.int32)
    return years, cuts


def routing(b, row, delay=0):
    seq = b.states[row.state].to_numpy(bool)
    if delay:
        seq = np.r_[np.zeros(delay, dtype=bool), seq[:-delay]]
    return np.where(seq, int(row.on), int(row.off)).astype(np.int32)


def run(b, root, style, block=96):
    start = perf_counter()
    ids = select_ids(b, style)
    years, cuts = periods(b)
    index, partial = boundaries(b.picks, b.sold, b.opening, b.mark, cuts)
    candidates = []
    n = len(ids)
    counts = 0
    total = 0
    checked = []
    rng = np.random.default_rng(112789)
    for name in b.states:
        state = b.states[name].to_numpy(bool)
        on, off = jumps(state, ids, b.sold)
        for i in range(0, n, block):
            end = min(n, i + block)
            val = all_pairs(
                i, end, ids, on, off, cuts, b.sold, b.curves, index, partial
            )
            total += (end - i) * n
            counts += int(np.sum(val[-1, :, :, 0] > -1e7))
            # 保留每个起始策略对应的最优另一侧，便于后续复核。
            for y, year in enumerate(years):
                for k, obj in enumerate(utility.CHOICES):
                    mat = val[y, :, :, k]
                    pick = np.argmax(mat, axis=1)
                    best = mat[np.arange(len(mat)), pick]
                    ok = best > -1e7
                    candidates.append(
                        pd.DataFrame(
                            dict(
                                state=name,
                                through=year,
                                objective=obj,
                                on=ids[i:end][ok],
                                off=ids[pick[ok]],
                                value=best[ok],
                            )
                        )
                    )
            if i == 0 or end == n:
                ra = int(rng.integers(i, end))
                rb = int(rng.integers(n))
                route = np.where(state, ids[ra], ids[rb])[None, :]
                account = bank.evaluate(b, route)
                for t, cut in enumerate(cuts):
                    manual = bank.summarize(account, 0, cut)
                    result = manual[list(utility.CHOICES)].to_numpy()[0]
                    require(
                        np.allclose(result, val[t, ra - i, rb], rtol=0.0, atol=1.0e-7),
                        "切换独立校验失败",
                    )
                    checked.append((name, years[t], int(ids[ra]), int(ids[rb])))
        print(name, n, total, round(perf_counter() - start, 2), flush=True)
    winners = pd.concat(candidates, ignore_index=True)
    require(total == n * n * len(b.states.columns), "切换网格未覆盖")
    order = winners.sort_values(
        ["through", "objective", "value", "state", "on", "off"],
        ascending=[True, True, False, True, True, True],
    )
    top = order.drop_duplicates(["through", "objective"])
    table(root / "rows.parquet", order)
    table(root / "top.csv", top)
    table(
        root / "checks.csv",
        pd.DataFrame(checked, columns=["state", "through", "on", "off"]),
    )
    results = compare(b, top, root, style)
    log = dict(
        entries=len(ids) - 1,
        states=len(b.states.columns),
        total=total,
        closed=counts,
        verified=len(checked),
        sha=digest(root / "rows.parquet"),
        top=digest(root / "top.csv"),
    )
    dump(root / "manifest.json", log)
    print(log, flush=True)
    print(
        results[
            (results.objective == "combined")
            & results.method.isin(["forward", "training", "rolling", "fitted"])
        ][["through", "state", "on", "off", "method", "n", "win", "equity", "dd"]]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def compare(b, picks, root, style):
    years, cuts = periods(b)
    report = []
    orders = []
    daily = []
    routes = []

    def account(row, route, method, start, stop):
        h, o = b.recheck(route, start, stop)
        metrics = gross.measure(h, o)
        v = utility.scores(*(metrics[k] for k in ("equity", "n", "w", "dd")))
        if method in ("training", "fitted"):
            require(
                abs(v[utility.CHOICES.index(row.objective)] - row.value) < 1.0e-7,
                "冠军不符",
            )
        keys = dict(
            id=len(report),
            objective=row.objective,
            through=row.through,
            method=method,
            state=row.state,
            on=row.on,
            off=row.off,
            first=h.day.iat[0],
            last=h.day.iat[-1],
            style=style,
        )
        report.append({**keys, **metrics, **dict(zip(utility.CHOICES, v, strict=True))})
        if len(o):
            orders.append(o.assign(id=keys["id"]))
        daily.append(h.assign(id=keys["id"]))
        routes.append(route)

    for row in picks.itertuples():
        route = routing(b, row)
        cutoff = cuts[np.nonzero(years == row.through)[0][0]]
        full = row.through == years[-1]
        account(row, route, "fitted" if full else "training", 0, cutoff)
        start = 0 if full else cutoff - 1
        if not full:
            account(row, route, "forward", start, cuts[-1])
        account(row, routing(b, row, 1), "delayed", start, cuts[-1])
        for leg in ["on", "off"]:
            a = int(getattr(row, leg))
            if a >= 0:
                account(
                    row, np.full(b.size[1], a, dtype=np.int32), leg, start, cuts[-1]
                )
    for obj, group in picks.groupby("objective"):
        roster = np.full(b.size[1], -1, np.int32)
        for y, cut in zip(years[:-1], cuts[:-1], strict=True):
            chosen = group[group.through.eq(y)]
            if not len(chosen):
                continue
            row = chosen.iloc[0]
            roster[cut - 1 :] = routing(b, row)[cut - 1 :]
        for t in (0, 2):
            entry = group[group.through.eq(years[t])]
            if len(entry):
                row = entry.iloc[0].copy()
                row["state"] = "年末更新"
                row["on"] = row["off"] = -1
                account(row, roster, "rolling", cuts[t] - 1, cuts[-1])
    results = pd.DataFrame(report)
    table(root / "reports.csv", results)
    table(root / "daily.parquet", pd.concat(daily, ignore_index=True))
    table(root / "orders.parquet", pd.concat(orders, ignore_index=True))
    np.save(root / "routes.npy", np.stack(routes).astype(np.int16))
    return results


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--label", default="menu")
    c.add_argument(
        "--style", choices=["tech", "all", "model", "frozen", "proof"], default="all"
    )
    c.add_argument("--early", action="store_true")
    c.add_argument("--block", type=int, default=96)
    opt = c.parse_args()
    init()
    with bg.active("proxy" if opt.early else "lagged"):
        b = bank.restore(opt.label)
        require((b.dates[0] < "20220101") == opt.early, "指定时期与输入冲突")
        run(
            b,
            gross.DIR / "switch" / opt.label / ("pairs_" + opt.style),
            opt.style,
            opt.block,
        )

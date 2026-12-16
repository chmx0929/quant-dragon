"""固定均线收复与多期限交集，单仓逐日执行，记录排名前后及拒买差异。"""

from itertools import product
from time import perf_counter
from numba import njit, prange
import numpy as np
import pandas as pd
from . import (
    bank,
    line_source as ls,
    rank_train as tr,
    rank_changes as rc,
    signal_switch as sw,
    relearn as rl,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = ls.lv.DIR / "menus"


def windows():
    rows = []
    known = set()

    def add(lo, hi, skip):
        mask = sum(1 << (w - 5) for w in range(lo, hi + 1) if w != skip)
        if mask in known or not mask:
            return
        known.add(mask)
        for need in range(1, mask.bit_count() + 1):
            rows.append(
                dict(
                    low=lo,
                    high=hi,
                    skip=skip,
                    mask=mask,
                    total=mask.bit_count(),
                    need=need,
                    include10=bool(mask & (1 << 5)),
                )
            )

    for w in range(5, 21):
        add(w, w, 0)
    for lo, hi in product(range(5, 21), repeat=2):
        if lo < hi:
            add(lo, hi, 0)
            if lo < 10 < hi:
                add(lo, hi, 10)
    z = pd.DataFrame(rows).rename_axis("line").reset_index()
    require(z.drop_duplicates(["mask", "need"]).shape == z.shape, "窗口重复")
    return z


@njit(cache=True, parallel=True)
def choose(rows, dates, flags, values, masks, threshold, n):
    ids = np.full((len(masks), n), -1, np.int32)
    counter = np.empty(65536, np.int8)
    counter[0] = 0
    for k in range(1, len(counter)):
        counter[k] = counter[k // 2] + k % 2
    for a in prange(len(masks)):
        mask = masks[a]
        need = threshold[a]
        best = np.full(n, -np.inf, np.float64)
        for i in range(len(rows)):
            t = dates[i]
            if counter[flags[i] & mask] >= need and values[i] > best[t]:
                ids[a, t] = rows[i]
                best[t] = values[i]
    return ids


def original(z, k, method=0):
    x = z.points
    allowed = (
        x["regular" + str(k)]
        & (x.r1 > 3.5)
        & (x.r1 < 9.8)
        & (x.amount >= 1)
        & (x.price >= 3)
        & (x.location > 0.42)
        & (x.companions > 0)
        & (x.participation >= 0.5)
    )
    if method:
        allowed &= x[["", "agreed", "clear", "endorsed"][method]] == 1
    return np.flatnonzero(allowed)


def proposals(z, index, cases):
    x = z.points.iloc[index]
    return choose(
        index.astype(np.int32),
        x.intra.to_numpy(),
        x.rise.to_numpy(),
        x.order.to_numpy(),
        cases["mask"].to_numpy(),
        cases.need.to_numpy(),
        len(z.days),
    )


def orders(z, ids, accepted, market, cap, sale):
    valid = (ids >= 0) & market
    plan = np.where(valid, z.points.j.to_numpy()[ids], -1).astype(np.int16)
    closed = np.full_like(plan, -1)
    filled = valid & accepted[ids] & (z.levels[ids] <= cap) & (z.event[ids] >= 0)
    closed[filled] = z.sales[z.event[ids[filled]], sale]
    i, t = np.where(filled)
    require(
        np.all(closed[i, t] >= t + 2)
        and (t < len(z.days) - 1).all()
        and (z.opening[t + 1, plan[i, t]] > 0).all(),
        "同日卖出或价格无效",
    )
    return plan, closed, z.opening, z.mark


def inspect(z, price, cases, year, risk):
    p, s = price[:2]
    first = max(0, int(z.days.searchsorted(str(year) + "0101")) - 1)
    idx = np.broadcast_to(np.arange(len(p), dtype=np.int16)[:, None], p.shape)
    full = np.ones(p.shape, bool)
    nav = tr.simulate(idx, full, *price, first, len(z.days))
    perf = bank.summarize(nav)
    total = []
    lines = cases[
        (cases.total == 1)
        | ((cases.low == 8) & (cases.high == 12))
        | ((cases.low == 9) & (cases.high == 11))
    ]
    for i in lines.line:
        o = rc.recheck(
            idx[i],
            full[i],
            price,
            first,
            z.days,
            z.codes,
            perf.loc[i, bank.DAILY].to_numpy(float),
        )
        for row in o:
            total.append(dict(**row, line=i, risk=risk, begin=year))
    focus = 10 - 5
    common = []
    for i in lines.line:
        k, stock = p[focus, first:], p[i, first:]
        a, b = s[focus, first:], s[i, first:]
        common.append(
            dict(
                begin=year,
                risk=risk,
                line=i,
                proposals=int((stock >= 0).sum()),
                common_days=int(((stock >= 0) & (k >= 0)).sum()),
                same=int(((stock >= 0) & (stock == k)).sum()),
                accepted=int((b >= 0).sum()),
                same_accepted=int(((b >= 0) & (a >= 0) & (k == stock)).sum()),
            )
        )
    return (
        perf.assign(line=cases.line, begin=year, risk=risk),
        pd.DataFrame(total),
        pd.DataFrame(common),
    )


def run():
    tic = perf_counter()
    cases = windows()
    table(DIR / "rules.csv", cases)
    combined = []
    ledger = []
    overlap = []
    for v, region in enumerate(rl.STAGES):
        z = ls.load(region)
        for risk in (2, 1, 3):
            ids = proposals(z, original(z, risk), cases)
            all_days = orders(z, ids[:16], z.regular[risk - 1], True, 0, 183)
            where = np.flatnonzero(z.ref.columns == 14)[0]
            require(
                np.array_equal(all_days[0], z.ref.picks[:, risk - 1, where])
                and np.array_equal(all_days[1], z.ref.sold[:, risk - 1, where]),
                "逐日买卖未复现",
            )
            price = orders(z, ids, z.regular[risk - 1], z.market[33], 0, 183)
            for year in sw.YEARS[v]:
                scores, receipts, com = inspect(z, price, cases, year, risk)
                combined.append(scores)
                ledger.append(receipts)
                overlap.append(com)
            print(region, risk, len(cases), round(perf_counter() - tic, 2), flush=True)
        del z
    results = pd.concat(combined, ignore_index=True)
    table(DIR / "performance.parquet", results)
    table(DIR / "orders.parquet", pd.concat(ledger, ignore_index=True))
    table(DIR / "coincidence.csv", pd.concat(overlap, ignore_index=True))
    files = ["rules.csv", "performance.parquet", "orders.parquet", "coincidence.csv"]
    dump(
        DIR / "audit.json",
        dict(
            lines=len(cases),
            tests=len(results),
            source=digest(__file__),
            files={k: digest(DIR / k) for k in files},
        ),
    )


def main():
    init()
    run()


if __name__ == "__main__":
    main()

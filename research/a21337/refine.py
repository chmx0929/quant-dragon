"""在各次训练选定的买点、市场门和状态上联合优化两腿的开盘阈值和退出参数。"""

import json
import numpy as np
import pandas as pd
from numba import njit, prange, set_num_threads

from .account import summaries
from .common import OUT, folder, load, dump
from .replay import Replay, stats, verify_single
from .rules import CAPS, EXITS
from .select import regimes, routing, description, metric


@njit(parallel=True, cache=True)
def cross_pairs(events, day, side, gaps, sale, book, caps):
    ns = sale.shape[1]
    arms = len(caps) * ns
    results = np.empty((arms, arms, 5))
    for a in prange(arms):
        i = np.int64(a)
        for j in range(arms):
            eq = peak = 1.0
            dd = 0.0
            free = n = w = left = 0
            for z in range(len(day)):
                if day[z] < free or eq <= 0.0:
                    continue
                k = i if side[z] else j
                e = events[z]
                if gaps[e] >= caps[k // ns]:
                    continue
                s = k % ns
                free = sale[e, s]
                value, high, low, local = book[e, s]
                dd = max(dd, local, 1.0 - eq * low / peak)
                peak = max(peak, eq * high)
                eq *= value
                if free >= 0:
                    n += 1
                    left += int(side[z])
                    w += int(value > 1.0)
                else:
                    break
            results[i, j, 0] = eq
            results[i, j, 1] = dd
            results[i, j, 2] = n
            results[i, j, 3] = w
            results[i, j, 4] = left
    return results


def refine(sim, y):
    base = json.loads((OUT / f"conditional_{y}.json").read_text(encoding="utf-8"))[
        "model"
    ]
    market = pd.read_csv(folder("recent") / "market.csv")
    end = int((market.day // 10000 <= y).sum())
    rg = regimes(market.iloc[: end - 1])[base["switch"]]
    leg = routing("recent", base)[: end - 1]
    days = np.arange(end - 1)
    ev = sim.events[leg[:, 0], days]
    gaps = load("recent", "entry_gap")
    days = days[(ev >= 0) & sim.gates[leg[:, 1], days] & (gaps[ev] < 1100)]
    idx = ev[days]
    et = load("recent", "event_t")[idx]
    ej = load("recent", "event_j")[idx]
    sales = sim.sold[idx].copy()
    book = summaries(et, ej, gaps[idx], sales, sim.opening, sim.mark, end)
    sales[sales >= end] = -1
    out = cross_pairs(
        np.arange(len(days)), days, rg[days], gaps[idx], sales, book, np.array(CAPS)
    )
    eq, dd, n, w, left = np.moveaxis(out, -1, 0)
    score = metric(eq, dd, n, w)
    good = np.minimum(left, n - left) >= 3 * (y - 2021)
    a, b = np.unravel_index(np.argmax(np.where(good, score, -np.inf)), score.shape)

    def adjust(leg, k):
        return leg[:2] + list(divmod(int(k), len(EXITS)))

    model = dict(
        switch=base["switch"], yes=adjust(base["yes"], a), no=adjust(base["no"], b)
    )
    result = dict(
        model=model,
        evaluations=int(score.size),
        valid=int(good.sum()),
        cutoff=int(market.day.iloc[end - 1]),
        yes=description(model["yes"]),
        no=description(model["no"]),
    )
    file = OUT / f"tuned_{y}.json"
    if file.exists() and json.loads(file.read_text(encoding="utf-8")) != result:
        raise RuntimeError("已有不同选参版本")
    dump(file, result)
    d, _ = sim.run(model, until=str(result["cutoff"]))
    verify_single(stats(d), out[a, b, :4])
    print(y, model, stats(d), flush=True)


if __name__ == "__main__":
    set_num_threads(10)
    sim = Replay("recent")
    for year in range(2023, 2027):
        refine(sim, year)

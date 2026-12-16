"""先在收盘候选里择股，再独立核对次日是否成交和绑定卖点。"""

from time import perf_counter
import numpy as np
import pandas as pd
from numba import njit, prange
from . import full_tape as ft, recipes, signal_history as sh, universal_links as ul
from .common import init, table, digest, dump
from ..settings import require

DIR = ft.DIR / "validation"


@njit(cache=True, parallel=True)
def choose(dates, start, styles, guard, gate, rank, modes, rules, markets, valid):
    best = np.full((len(rules), len(start) - 1), -1, np.int32)
    for i in prange(len(rules)):
        shape, a, b, c, d, e = rules[i]
        for t in range(len(start) - 1):
            if not markets[d, t]:
                continue
            high = -np.inf
            selected = -1
            for r in range(start[t], start[t + 1]):
                if (
                    dates[r] == t
                    and valid[r]
                    and styles[r, shape]
                    and modes[r, e]
                    and guard[r, a]
                    and gate[r, b]
                ):
                    score = rank[r, c]
                    if score > high:
                        high = score
                        selected = r
            best[i, t] = selected
    return best


def fills(z, index, allowed, cap, sold):
    j = z.points.j.to_numpy()
    plan = np.where(index >= 0, j[index], -1).astype(np.int16)
    actual = (
        (index >= 0)
        & allowed[index]
        & (z.levels[index] <= np.asarray(cap)[:, None])
        & (z.event[index] >= 0)
    )
    i, t = np.where(actual)
    positions = np.full_like(plan, -1)
    positions[i, t] = z.sales[z.event[index[i, t]], np.asarray(sold)[i]]
    require(
        (positions[i, t] >= t + 2).all()
        and (t + 1 < len(z.days)).all()
        and (plan[i, t] >= 0).all()
        and (z.opening[t + 1, plan[i, t]] > 0).all(),
        "无效开仓或退出",
    )
    return plan, positions


def original(x):
    a, b = recipes.filters(x)
    c = np.column_stack(
        [np.ones(len(x), bool), x.agreed == 1, x.clear == 1, x.endorsed == 1]
    )
    return recipes.shapes(x), a, b, recipes.ranks(x), c


def trial(stage):
    tic = perf_counter()
    z = ft.load(stage)
    folder = DIR / stage
    folder.mkdir(exist_ok=True, parents=True)
    b = sh.original(stage == "past")
    require(
        np.array_equal(z.days, b.days)
        and np.array_equal(z.codes, b.codes)
        and np.array_equal(z.opening, b.prices[2], equal_nan=True)
        and np.array_equal(z.mark, b.prices[3], equal_nan=True),
        "结算数据不符",
    )
    x = z.points
    days = x.intra.to_numpy(np.int32)
    start = np.searchsorted(days, np.arange(len(z.days) + 1))
    rules = ul.axes(b.book)
    signals = original(x)
    print(stage, len(x), len(rules), round(perf_counter() - tic, 2), flush=True)
    comparisons = []
    picks = []
    for risk, (p, s) in enumerate(b.view[3], 1):
        valid = x["regular" + str(risk)].to_numpy()
        ids = choose(days, start, *signals, rules, z.market, valid)
        require(np.all(days[ids[ids >= 0]] == np.where(ids >= 0)[1]), "时间错误")
        q, h = fills(z, ids, z.regular[risk - 1], b.book.cap, b.book.sell)
        diff = np.count_nonzero(q != p)
        leave = np.count_nonzero(s != h)
        if diff or leave:
            i, t = np.where((q != p) | (s != h))
            for a, j in zip(i[:5], t[:5], strict=True):
                print(a, j, b.days[j], q[a, j], p[a, j], h[a, j], s[a, j], flush=True)
        require(diff == 0 and leave == 0, f"核对失败 {risk}/{diff}/{leave}")
        comparisons.append(
            dict(
                stage=stage,
                risk=risk,
                size=int(p.size),
                proposed=int((p >= 0).sum()),
                accepted=int((s >= 0).sum()),
                plans=diff,
                sales=leave,
            )
        )
        picks.append(ids)
        print(comparisons[-1], round(perf_counter() - tic, 2), flush=True)
    np.savez_compressed(folder / "plans.npz", entries=np.stack(picks))
    table(folder / "results.csv", pd.DataFrame(comparisons))
    dump(
        folder / "audit.json",
        dict(
            inputs=digest(ft.DIR / stage / "audit.json"),
            source=digest(__file__),
            files={q: digest(folder / q) for q in ("plans.npz", "results.csv")},
        ),
    )


def main():
    init()
    for stage in ("past", "recent"):
        trial(stage)


if __name__ == "__main__":
    main()

"""错单训练只见每次截止日前的行情。一次拒买、一次无法卖出、三笔同拒均从窗口起点复跑。"""

from __future__ import annotations

from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, grid, guard, ledger
from . import engine as e
from .inputs import FIRST, check
from .rules import OLD

TERMS = ((4, 7), (3, 7), (5, 7), (4, 8))
SCORES = ("ordinary", "failure", "diversified")
KINDS = (
    ("extend", 0, 625),
    ("serial_part", 0, 625),
    ("half", 0, 625),
    ("half", 1, 625),
    ("half", 1, 75),
    ("both", 1, 75),
    ("relation", 0, 625),
    ("relation", 2, 75),
    ("half", 2, 75),
)
PROTECT = (
    ("fast", 0, 0, 0, 0),
    ("fast", 200, 0, 1, 1),
    ("fast", 200, 50, 0, 0),
    ("slow", 200, 50, 0, 0),
    ("both", 300, 0, 0, 0),
)


def models(base):
    """先固定顺序。完全同分时首个入选，不另以未来胜率决胜。"""
    for (a, b), money, (kind, gate, cap), (side, stop, draw, full, cool) in product(
        TERMS, (0, 1, 2, 4), KINDS, PROTECT
    ):
        level = guard.LEVELS.index((stop, draw, full, cool))
        yield guard.make(
            base,
            dict(
                kind=kind,
                money=money,
                expiry=a,
                second=b,
                gate=gate,
                cap=cap,
                level=level,
                side=side,
            ),
        )


def actual(data, start, p):
    z, g, _, lots = e.run(data, p, start=start)
    d = ledger.trades(data, g, lots)
    winners = (
        d.loc[(d.sell > 0) & (d.growth > 0)]
        .sort_values("growth", ascending=False, kind="stable")
        .head(3)
    )
    assert len(winners) == 3 and winners.sell.max() <= data.days[-1]
    return (
        z,
        np.flatnonzero(g.release > 0) + data.lo(start),
        data.days.searchsorted(winners.buy),
    )


def failures(data, start, p, bids, common):
    z, sells, top = actual(data, start, p)
    lo = data.lo(start)
    n = len(data.days) - lo
    k = len(bids)
    m = k + len(sells)
    a = np.full((m + 2, len(common), 3), -1, np.int32)
    a[:k, 0, 0] = bids
    a[k:m, 0, 0] = sells
    a[:k, 0, 1] = 0
    a[k:m, 0, 1] = 1
    for i, days in enumerate((top, common)):
        a[m + i, : len(days), 0] = days
        a[m + i, : len(days), 1] = 0
    assert len(common) >= 3 and k and len(sells) and a[:, :, 0].max() < len(data.days)
    x = batch.shocks(data, p, a, start=start).to_numpy()
    s1, s2 = grid.value(x[-2:], n)
    lg = np.log1p(z.gain)
    loss = max(0.0, lg - np.log1p(x[:m, 0].min())) * 242 / n
    delta = max(0.0, x[:m, 1].max() - z.dd)
    ix = x[:m, 0].argmin()
    return dict(
        gap=delta,
        loss=loss,
        penalty=-1.5 * delta - 0.5 * loss + 0.25 * min(s1, s2),
        miss=len(bids),
        blocked=len(sells),
        bad_buy=x[:k, 0].min(),
        bad_sell=x[k:m, 0].min(),
        worst_buy=x[:k, 1].max(),
        worst_sell=x[k:m, 1].max(),
        bad_type="buy" if ix < k else "sell",
        worst_day=data.days[a[ix, 0, 0]],
        top_days=" ".join(map(str, data.days[top])),
        own_gain=x[m, 0],
        own_dd=x[m, 1],
        common_gain=x[m + 1, 0],
        common_dd=x[m + 1, 1],
    )


def evaluate(data, base, window):
    start, end = grid.WINDOWS[window]
    sub = grid.through(data, start, end)
    lo = sub.lo(start)
    n = len(sub.days) - lo
    bids = (
        np.flatnonzero(
            (sub.days >= start) & (sub.t.code >= 0) & (sub.days < sub.days[-1])
        )
        + 1
    )
    common = np.unique(np.concatenate([actual(sub, start, p)[2] for p in OLD.values()]))
    group = list(models(base))
    assert len(group) == len(set(group))
    modes = grid.PAST if window == "past" else grid.MODES
    x = [batch.frame(sub, group, start=start, mode=m).to_numpy() for m in modes]
    vals = np.stack([grid.value(v, n) for v in x])
    table = pd.DataFrame(x[0], columns=e.FIELDS)
    table["base"] = base
    table["idx"] = np.arange(len(group))
    table["window"] = window
    table["eligible"] = np.all(np.array([v[:, 3] * 242 >= n * 8 for v in x]), axis=0)
    table["ordinary"] = (
        0.5 * vals.mean(axis=0) + 0.25 * vals.min(axis=0) + 0.25 * vals[0]
    )
    table["low_gain"] = np.min([a[:, 0] for a in x], axis=0)
    table["high_dd"] = np.max([a[:, 1] for a in x], axis=0)
    table["common_days"] = " ".join(map(str, sub.days[common]))
    f = pd.DataFrame(failures(sub, start, p, bids, common) for p in group)
    table = pd.concat([table, f], axis=1)
    table["failure"] = table.ordinary + table.penalty
    table["diversified"] = table.failure - 0.25 * (
        table.t6 + (table.peak_age - 0.40).clip(lower=0)
    )
    return table


def run(data):
    check()
    start = monotonic()
    arr = []
    peak = []
    for base, window in product(grid.BASES, grid.WINDOWS):
        table = evaluate(data, base, window)
        arr.append(table)
        for col in SCORES:
            take = table[table.eligible]
            assert len(take) > 0
            winner = table.loc[take[col].idxmax()]
            peak.append(
                dict(score=col, total=len(table), passed=len(take), **winner.to_dict())
            )
        print(
            "reselect",
            base,
            window,
            len(table),
            round(monotonic() - start, 1),
            flush=True,
        )
    return dict(peaks=pd.DataFrame(peak), scores=pd.concat(arr, ignore_index=True))


def policies(tables):
    v = tables["peaks"]
    out = {}
    for base in grid.BASES:
        group = list(models(base))
        for col in SCORES:
            a = v[(v.base == base) & (v.score == col)].set_index("window")
            policy = {day: group[int(a.at[k, "idx"])] for k, day in grid.PERIOD.items()}
            name = "retry_" + base + "_" + col
            out[name + "_freeze"] = policy[FIRST]
            out[name + "_walk"] = policy
            out[name + "_post"] = group[int(a.at["post", "idx"])]
    return out

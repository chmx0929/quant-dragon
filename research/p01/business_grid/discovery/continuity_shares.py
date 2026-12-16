"""同一交易次序下，比较初始份额和仅在两个子账户同为空仓时的现金再分配。"""

from itertools import product
import pandas as pd
import numpy as np
from numba import njit
from . import (
    continuity as ct,
    continuity_review as cr,
    continuity_variants as cv,
    shares,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = ct.DIR / "shares"


@njit(cache=True)
def compound(prices, flat, buckets, weight):
    old = buckets[0]
    out = np.empty_like(prices)
    out[0, 0] = weight
    out[0, 1] = 1.0 - weight
    count = 0
    for day in range(1, len(prices)):
        left = out[day - 1, 0] * (prices[day, 0] / prices[day - 1, 0])
        right = out[day - 1, 1] * (prices[day, 1] / prices[day - 1, 1])
        if flat[day] and buckets[day] != old:
            count += 1
            old = buckets[day]
            total = left + right
            left = weight * total
            right = (1.0 - weight) * total
        out[day, 0] = left
        out[day, 1] = right
    return out, count


def main():
    init()
    h = cr.read(cr.DIR, "daily.parquet")
    o = cr.read(cr.DIR, "orders.parquet")
    meta = ct.layout()[3]
    base = dict(zip(cv.NAMES, meta.loc[list(cv.KEYS), "first"], strict=True))
    rows = []
    tracks = []
    years = []
    for (label, start), q in h.groupby(["algo", "begin"]):
        z = o[(o.algo == label) & (o.begin == start) & o.entry.ne("")]
        dates = q.day.to_numpy()
        positions, _ = shares.schedule(dates, z, 2)
        flat = ~positions.any(axis=1)
        values = q[["slot_0", "slot_1"]].to_numpy(float)
        for k in range(2):
            sub = z[z.slot == k]
            n = int(sub.exit.ne("").sum())
            hits = int(sub.net.gt(0.0).sum())
            tracks.append(
                dict(
                    algo=label,
                    begin=start,
                    seat=k,
                    closed=n,
                    won=hits,
                    equity=values[-1, k],
                    dd=1.0 - np.min(values[:, k] / np.maximum.accumulate(values[:, k])),
                    weight=base[label] if k == 0 else (1.0 - base[label]),
                    sessions=int(positions[:, k].sum()),
                )
            )
        for weight, cycle in product(
            [*np.arange(0.1, 0.951, 0.025), 1.0 / 3, 2.0 / 3], shares.CYCLES
        ):
            weight = round(weight, 10)
            period = shares.periods(dates, cycle)
            path, count = compound(values, flat, period, weight)
            nav = path.sum(axis=1)
            if cycle == "独立复投":
                require(
                    np.allclose(
                        nav,
                        values @ np.array([weight, 1.0 - weight]),
                        rtol=1e-10,
                        atol=1e-10,
                    ),
                    "独立复投不符",
                )
            if weight == base[label]:
                direct, events = shares.fractions(values, flat, period, weight)
                require(
                    count == events
                    and np.allclose(direct, path, rtol=1e-11, atol=1e-11),
                    "调仓现金复算不同",
                )
                if cycle == "独立复投":
                    require(
                        np.allclose(q.nav, nav, rtol=1e-11, atol=1e-11), "原始净值变化"
                    )
                    for yr in range(start, 2027):
                        i = int(dates.searchsorted(str(yr) + "0101"))
                        last = int(dates.searchsorted(str(yr + 1) + "0101"))
                        reset = nav[max(0, i - 1) : last]
                        settled = z[z.exit.str.startswith(str(yr))]
                        item = shares.path_stats(reset / reset[0], settled.net)
                        if item["n"] == 0:
                            item["combined"] = np.nan
                        years.append(dict(algo=label, begin=start, year=yr, **item))
            metric = shares.path_stats(nav, z.net)
            fraction = path[:, 0] / nav
            rows.append(
                dict(
                    algo=label,
                    begin=start,
                    cycle=cycle,
                    weight=weight,
                    main=weight == base[label],
                    events=count,
                    peak=max(fraction.max(), 1.0 - fraction.min()),
                    final_first=fraction[-1],
                    **metric,
                )
            )
    a = pd.DataFrame(rows)
    reported = utility.annotate(a.drop(columns="combined"))
    require(
        np.allclose(a.combined, reported.combined, atol=1e-10, rtol=1e-10),
        "综合计算不同",
    )
    for k, data in (
        ("comparison.csv", a),
        ("by_slot.csv", pd.DataFrame(tracks)),
        ("years.csv", pd.DataFrame(years)),
    ):
        table(DIR / k, data)
    dump(
        DIR / "audit.json",
        dict(n=len(a), files={f.name: digest(f) for f in DIR.glob("*.csv")}),
    )
    print(len(a), len(tracks), len(years))


if __name__ == "__main__":
    main()

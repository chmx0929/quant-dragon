"""单买单卖候选的对称故障、额外卖单失败、断点、滚动和收益集中度。"""

from __future__ import annotations
from itertools import product
import numpy as np
import pandas as pd

from .balance import MAIN
from .config import STARTS, CUT, DIRECT, write
from .guarded import History, BASE
from .resilience import windows, groups, faults, penetrated, random_miss, quick, compare
from .single import strategies, MAIN_NAMES, R25
from .drivers import effects
from .exposure import scale
from .balance import weighted
from .feedback import feedback, signal
from .exposure import stock
from .balance import clipped
from .reoffer import policy


def baseline(a, s):
    v = strategies(a, s)
    return {tag: v[tag] for tag in MAIN_NAMES}


def extras(a, bundle, s):
    v = quick(a.run(s, BASE))
    f = a.frame(s, R25)
    shock = np.zeros((len(a.days), 3))
    results = []
    for day, row in f[(f.active > 0) & (f.sold == 1) & (f.late < 2)].iterrows():
        loc = a.days.searchsorted(day)
        shock[loc, 2] = 2
        for tag, (b, r, k) in bundle.items():
            if r != R25:
                continue
            q = quick(b.run(s, r, shock=shock))
            results.append(
                dict(
                    start=s,
                    tag=tag,
                    failure="delay",
                    day=day,
                    signal=a.days[int(row.src)],
                    code=a.x.stocks[abs(int(row.sid))],
                    **compare(v, q),
                )
            )
        shock[loc, 2] = 0
    return results


def neighbors(a, s):
    source = feedback(a)
    reference = {
        mode: quick(a.run(s, BASE, mode))
        for mode in ("matched", "open", "miss", "direct")
    }
    variants = []
    z = clipped(stock(a, 14)[0].atr.to_numpy())
    for n in (10, 15, 20, 25, 30):
        switch = signal(a.days, source, n=n) > 0
        for amplitude, safety in product((0.25, 0.5, 0.75), (0.90, 0.95, 1.0)):
            w = scale(np.where(switch, 1.0 + amplitude * (z - 1.0), 1.0) * safety)
            b = weighted(a, w)
            for bp in (15, 20, 25, 30, 35):
                for mode, ref in reference.items():
                    f = b.run(s, policy(bp, 2), mode)
                    variants.append(
                        dict(
                            start=s,
                            mode=mode,
                            duration=n,
                            weight=amplitude,
                            reserve=safety,
                            price=bp,
                            **compare(ref, quick(f)),
                        )
                    )
    return variants


def evaluate():
    names = MAIN_NAMES
    periods, missing, delays, depth, random, details, annual, params, contributions = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    for early in (False, True):
        a = History(early)
        bundle = baseline(a, int(a.days[0]))
        periods += windows(a, bundle, early)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            history, transactions, year = effects(a, bundle, s)
            details += history
            contributions += transactions
            annual += year
            missing += faults(a, bundle, s)[0]
            delays += extras(a, bundle, s)
            params += neighbors(a, s)
            if s in (MAIN, CUT, DIRECT):
                depth += penetrated(a, bundle, s)
                random += random_miss(a, bundle, s)
    groups(periods, "single", names)
    write("single_impact", details)
    write("single_contributions", pd.concat(contributions, ignore_index=True))
    write("single_ex_year", annual)
    write("single_faults", missing)
    write("single_delay", delays)
    write("single_outages", random)
    write("single_depth", depth)
    p = pd.DataFrame(params)
    write("single_neighbors", p[p["mode"].eq("matched")])
    records = []
    for (s, mode, reserve, strength), g in p.groupby(
        ["start", "mode", "reserve", "weight"]
    ):
        records.append(
            dict(
                start=s,
                mode=mode,
                reserve=reserve,
                weight=strength,
                n=len(g),
                positive=(g.relative > 1e-10).sum(),
                lowest=g.relative.min(),
                median=g.relative.median(),
                higher_dd=(g.dd_delta > 1e-10).sum(),
                highest_dd=g.dd_delta.max(),
                score_up=(g.score_delta > 1e-10).sum(),
            )
        )
    write("single_sensitivity", records)
    f = pd.DataFrame(details)
    print(
        f[(f.start == MAIN) & (f.reference == "v4")][
            ["tag", "relative", "less1", "less3", "less5", "least_ex_year"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()

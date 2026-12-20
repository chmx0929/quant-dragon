"""按同一笔历史日历干预所有账户。极端卖出日从已改变的账户上重新寻找。"""

from __future__ import annotations

from itertools import combinations
from math import comb
from time import monotonic

import numpy as np
import pandas as pd

from . import boundary, credible, failures, oracle, stress
from . import engine as e
from . import rules as r

KEYS = (*r.OLD, "L35_hold", "L35", "L35_part", "L35_U", "L45", "L45_U")


def run(data, raw):
    t0 = monotonic()
    src = credible.strict(data)
    main, extra = boundary.make(src)
    plans = {tag: {**main, **extra}[tag] for tag in KEYS}
    sales = []
    verified = []
    collisions = []
    distributions = []
    targeted = []
    ix = stress.signals(src) + 1
    bought = {}
    for tag, p in plans.items():
        bought[tag] = e.run(src, p)[1].loc[src.days[ix], "used"].to_numpy() > 0
        a, b, _ = failures.stress_one(src, tag, p, raw)
        sales.extend(a)
        verified.extend(b)
        print(
            "严格卖出中断",
            tag,
            sum(x["n"] for x in a),
            round(monotonic() - t0, 1),
            flush=True,
        )
    for n in (1, 2, 3):
        same = np.asarray(list(combinations(range(len(ix)), n)), dtype=np.int32)
        assert len(same) == comb(len(ix), n)
        curves = {}
        for tag, p in plans.items():
            record, x = stress.skip_combinations(src, tag, p, n)
            assert len(x) == len(same)
            distributions.append(record)
            for target in ("max_dd_days", "min_days"):
                dates = record[target]
                ev = e.faults(src.t)
                d = np.array([int(x) for x in dates.split()])
                ev[src.days.searchsorted(d), 0] = -1
                stats, g, *_ = e.run(src, p, shock=ev)
                assert (g.loc[d, "used"] == 0).all()
                assert (
                    abs(
                        (stats.dd - record["dd"])
                        if target == "max_dd_days"
                        else (stats.gain - record["min_gain"])
                    )
                    < 1e-10
                )
                verified.append(
                    dict(
                        tag=tag,
                        kind="buy" + str(n),
                        measure=target,
                        dates=dates,
                        **oracle.verify(src, p, raw, shock=ev),
                    )
                )
            for other, z in curves.items():
                delta = x - z
                win = delta > 1e-10
                win[:, 2] = delta[:, 2] < -1e-10
                both = (bought[other] & bought[tag])[same].all(1)
                for group, idx in (("all", np.ones(len(x), bool)), ("shared", both)):
                    eligible = np.nonzero(idx)[0]
                    w = win[idx]
                    spread = np.log1p(x[idx, 0]) - np.log1p(z[idx, 0])
                    gap = delta[idx, 2]
                    for extremum, at in (
                        ("log", np.argmin(spread)),
                        ("dd", np.argmax(gap)),
                    ):
                        pos = eligible[at]
                        row = dict(
                            tag=tag,
                            against=other,
                            days=n,
                            group=group,
                            extreme=extremum,
                            dates=" ".join(map(str, src.days[ix[same[pos]]])),
                            gain=x[pos, 0],
                            reference_gain=z[pos, 0],
                            dd=x[pos, 2],
                            reference_dd=z[pos, 2],
                        )
                        targeted.append(row)
                    collisions.append(
                        dict(
                            tag=tag,
                            against=other,
                            days=n,
                            group=group,
                            n=len(w),
                            gain=w[:, 0].mean(),
                            win=w[:, 1].mean(),
                            safer=w[:, 2].mean(),
                            sharpe=w[:, 3].mean(),
                            log_min=spread.min(),
                            log_p05=np.quantile(spread, 0.05),
                            log_mid=np.median(spread),
                            dd_p95=np.quantile(gap, 0.95),
                            dd_max=gap.max(),
                            all=w.all(1).mean(),
                        )
                    )
            curves[tag] = x
            print(
                "相同买单中断", n, tag, len(x), round(monotonic() - t0, 1), flush=True
            )
    return dict(
        buy=pd.DataFrame(distributions),
        sell=pd.DataFrame(sales),
        proof=pd.DataFrame(verified),
        pairs=pd.DataFrame(collisions),
        targeted=pd.DataFrame(targeted),
    )

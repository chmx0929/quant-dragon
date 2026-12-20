"""故障日期来自回测后的定位，只用于展示持仓到后续机会的变化。"""

from __future__ import annotations

from collections import defaultdict

import pandas as pd

from research.multi_v4_20261220.audit import name_at, names

from . import catalog, ledger, oracle
from . import engine as e

CASES = [
    ("late_sell", "H10", "sell", 20230828, 20230821, 20230911),
    ("week", "H10", "buy", 20241023, 20241011, 20241120),
    ("week", "D10", "buy", 20241023, 20241011, 20241120),
    ("winner", "H10", "buy", 20250520, 20250516, 20250611),
    ("august", "H10", "swap", 20250819, 20250812, 20250904),
    ("february", "H10", "swap", 20250218, 20250206, 20250312),
    ("chain", "H10", "month", 202502, 20250206, 20250312),
    ("both", "H10", "both", 20250218, 20250206, 20250312),
    ("proceeds", "H10", "sell", 20250218, 20250206, 20250312),
    ("reopen", "H10", "buy", 20230829, 20230821, 20230911),
    ("miss_three", "H10", "many", 20230829, 20230821, 20240220),
]


def named(x):
    a = x.copy()
    if "symbol" in a.columns:
        right = "day" if "day" in a.columns else "buy"
        a["name"] = [
            name_at(names(), c, d) for c, d in zip(a.symbol, a[right], strict=True)
        ]
    return a


def run(data, raw):
    records = defaultdict(list)
    plans = catalog.from_archive(("H10", "D10"))
    for label, k, kind, day, start, last in CASES:
        p = plans[k]
        i = data.lo(day)
        ev = e.faults(data.t)
        if kind == "buy":
            ev[i, 0] = -1
        if kind in ("sell", "both"):
            ev[i, 1] = -1
        if kind in ("swap", "both"):
            ev[i, 3] = 1
        if kind == "month":
            ev[data.days // 100 == day, 3] = 1
        if kind == "many":
            ev[data.days.searchsorted([20230829, 20240125, 20240207]), 0] = -1
        for action in ("original", "changed"):
            test = ev if action == "changed" else None
            args = dict(case=label, tag=k, simulation=action)
            proof = oracle.verify(data, p, raw, shock=test)
            stat, g, book = ledger.details(data, p, raw, shock=test)
            z = g.loc[start:last]
            at = z.dd.idxmax()
            basis = g.nav.loc[:at].idxmax()
            records["result"].append(
                pd.DataFrame(
                    [
                        dict(
                            **args,
                            change=kind,
                            when=day,
                            peak=basis,
                            trough=at,
                            local=g.dd.loc[at],
                            week_gain=z.nav.iloc[-1]
                            / g.nav.shift(fill_value=1.0).loc[z.index[0]]
                            - 1,
                            **stat.to_dict(),
                            delta=proof["delta"],
                        )
                    ]
                )
            )
            for name in ("deals", "plans", "orders", "nav", "triggers"):
                x = book[name]
                ix = (
                    x.buy.between(start, last)
                    if name == "deals"
                    else x.day.between(start, last)
                )
                if ix.any():
                    records[name].append(named(x[ix]).assign(**args))
    return {k: pd.concat(v, ignore_index=True) for k, v in records.items()}

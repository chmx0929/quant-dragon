"""先重放六个旧账户及关换股后的两组。每次开账都清空分支成交流水。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import pandas as pd

from research.rotation_v4_20261220 import (
    boundary,
    credible,
    engine,
    intrareport,
    ledger,
    oracle,
)
from research.rotation_v4_20261220 import (
    storage as archive,
)

from .inputs import DIRECT, FIRST, OLD, check


def models(data):
    p, q = boundary.make(data)
    items = {**p, **q}
    out = {k: items[k] for k in OLD}
    for name, x in (("C35", "L35"), ("C45", "L45_U")):
        base = items[x]
        for suffix, n in (("", 4), ("_0", 0), ("_1", 1), ("_2", 2)):
            out[name + suffix] = {
                i: replace(p, left=p.left._replace(style=3, parallel=0, extra=n))
                for i, p in base.items()
            }
    return out


def run(data, raw):
    check()
    schedules = models(data)
    old = intrareport.joined("annual")
    nav = intrareport.joined("nav")
    trades = intrareport.joined("deals")
    recent = archive.get("footprint", "summary")
    latest = recent[recent.source == "recent"].set_index("tag")
    strict = credible.strict(data)
    fields = "gain dd win n sharpe vol".split()
    out = defaultdict(list)
    for label, sample, beg in (
        ("main", data, FIRST),
        ("strict", strict, FIRST),
        ("recent", strict, DIRECT),
        ("recent_original", data, DIRECT),
    ):
        for k, p in schedules.items():
            info = dict(tag=k, sample=label)
            s, g, tables = ledger.details(sample, p, raw, start=beg)
            out["proof"].append(
                pd.DataFrame([dict(**info, **oracle.verify(sample, p, raw, start=beg))])
            )
            year = pd.DataFrame(ledger.annual(k, g, sample=label))
            out["annual"].append(year)
            out["nav"].append(tables["nav"].assign(**info))
            out["trades"].append(tables["deals"].assign(**info))
            out["orders"].append(tables["orders"].assign(**info))
            out["summary"].append(pd.DataFrame([dict(**info, **s.to_dict())]))
            if k not in OLD:
                assert g.swap_orders.sum() == 0 and g.swap_buys.sum() == 0
            name = "L35_hold" if k == "C35" else k
            if name not in OLD and name != "L35_hold":
                continue
            if beg == FIRST:

                def original(x):
                    return x[(x.source == label) & (x.tag == name)]

                for table, ref, index, keys in (
                    (year, original(old), "year", fields + ["cumulative", "w"]),
                    (
                        g.reset_index(),
                        original(nav),
                        "day",
                        "nav cash locked sold won used release gross held".split(),
                    ),
                    (
                        tables["deals"],
                        original(trades),
                        "signal",
                        "buy sell cost growth ret gain win".split(),
                    ),
                ):
                    a = table.set_index(index).sort_index()
                    b = ref.set_index(index).sort_index()
                    assert a.index.equals(b.index)
                    err = abs(a[keys] - b[keys]).max().max()
                    assert err < 1.0e-8
                    out["delta"].append(
                        pd.DataFrame(
                            [dict(**info, group=index, n=len(a), max_error=err)]
                        )
                    )
            elif label == "recent":
                row = latest.loc[name]
                cols = [f for f in fields if f in row.index]
                assert len(cols) >= 4
                err = abs(s[cols] - row[cols]).max()
                assert err < 1.0e-8
                out["delta"].append(
                    pd.DataFrame(
                        [dict(**info, group="recent", n=len(cols), max_error=err)]
                    )
                )
        print("复核", label, flush=True)
    for label, beg, end, mode in (
        ("reg_before", FIRST, DIRECT, "matched"),
        ("reg_2025", FIRST, 20260101, "matched"),
        ("year26", 20260101, None, "matched"),
        ("pressure", FIRST, None, "joint_late"),
        ("recent_pressure", DIRECT, None, "joint_late"),
        ("recent_only", DIRECT, None, "strictOpen"),
        ("recent_five", DIRECT, None, "fiveKnown"),
    ):
        for k, p in schedules.items():
            v = engine.run(strict, p, beg, mode, end=end)[0]
            out["checks"].append(
                pd.DataFrame([dict(tag=k, sample=label, **v.to_dict())])
            )
    return {k: pd.concat(v, ignore_index=True) for k, v in out.items()}

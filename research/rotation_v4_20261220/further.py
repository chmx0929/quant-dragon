"""补充组的成交失配、强制重启、持仓时间和资金扰动。与原组相同实现。"""

from __future__ import annotations

from time import monotonic

import pandas as pd

from . import (
    catalog,
    challenge,
    effects,
    history,
    linkage,
    resample,
    sensitivity,
    storage,
)


def run(data, old):
    t = monotonic()
    plans = challenge.focus()
    selected = {k: plans[k] for k in ("U", "U80", "U80_hold", "T30", "H80", "T_cash")}
    prices = storage.get("challenge", "switches")
    states = storage.get("challenge", "states")
    raw = []
    individual = []
    sweep = []
    edge = []
    for k, p in plans.items():
        raw += effects.sources(
            data, k, p, prices[(prices.tag == k) & (prices["mode"] == "matched")]
        )
        individual += effects.triggers(
            data, k, p, states[(states.tag == k) & (states["mode"] == "matched")]
        )
        if k in selected and k != "U80_hold":
            totals, rows, _ = linkage.apportion(data, k, p)
            sweep.append(totals)
            edge.extend(rows)
    print("拆分归因", len(raw), round(monotonic() - t, 1), flush=True)
    all_ = history.annual(data, old, plans)
    grouped = {
        **catalog.from_archive((*catalog.OLD, "H0", "H10", "H75", "H_serial")),
        **plans,
    }
    tests = history.months(data, grouped)
    prior = resample.blocks(data, grouped)
    print("时间压力", round(monotonic() - t, 1), flush=True)
    varies = sensitivity.changed(
        data, {k: list(sensitivity.neighbors(v)) for k, v in selected.items()}
    )
    return dict(
        **all_,
        **tests,
        **prior,
        interrupt=pd.DataFrame(raw),
        one=pd.DataFrame(individual),
        attribution=pd.DataFrame(sweep),
        shares=pd.DataFrame(edge),
        changes=varies,
        profiles=sensitivity.summarized(varies),
        placebo=sensitivity.fake(data, selected),
        cluster=effects.combined(data, plans),
    )

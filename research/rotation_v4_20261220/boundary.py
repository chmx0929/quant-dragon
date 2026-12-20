"""固定已入账的两个资金网格位置。只补齐原评分高点与渐变高点的同口径证据。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from . import (
    auctionproof,
    capital,
    credible,
    evidence,
    grid,
    inputs,
    integrity,
    ledger,
    oracle,
    publication,
    storage,
    stress,
)
from . import engine as e

EXTRAS = {"L45_U": "U80", "L45": "H10"}


def make(data):
    model = auctionproof.policies(data)
    alloc = capital.funds(data, [(1, 40, 45)])[0]
    extra = {k: capital.daily(data, model[t], alloc) for k, t in EXTRAS.items()}
    return model, extra


def peaks():
    table = storage.get("capital", "grid")
    x = table[(table.origin == inputs.FIRST) & (table["mode"] == "matched")].copy()
    old = storage.get("correction", "peaks")
    result = []
    for marks, k in ((old, "earlier"), (x, "gradient")):
        tmp = marks.copy()
        tmp["main"] = grid.value(tmp[e.FIELDS].to_numpy(), 887)
        for name, field in [("gain", "gain"), ("main", "main"), ("sr", "sharpe")]:
            row = tmp.loc[tmp[field].idxmax()]
            result.append(
                dict(
                    section=k,
                    by=name,
                    best=row[field],
                    gain=row.gain,
                    dd=row.dd,
                    win=row.win,
                    sharpe=row.sharpe,
                    main=row.main,
                )
            )
    peak = x.iloc[np.argmax(grid.value(x[e.FIELDS].to_numpy(), 887))]
    assert (peak.tag, peak["view"], peak.width, peak.power) == ("U80", 1, 40, 45)
    return pd.DataFrame(result)


def run(data, raw):
    src = credible.strict(data)
    models, extra = make(data)
    base = storage.get("auctionproof", "summary")
    base = base[(base.proof == "volume") & ~base.reject_titles].set_index(
        ["tag", "mode"]
    )
    reference = storage.get("capital", "grid")
    ref = reference.query(
        "origin==20230410 and view==1 and width==40 and power==45"
    ).set_index(["tag", "mode"])
    rows = defaultdict(list)
    annual = []
    tests = []
    summaries = []
    checks = []
    for k, p in {**models, **extra}.items():
        cases = [("strict", src, "matched")]
        if k in extra:
            cases.extend(
                (
                    ("main", data, "matched"),
                    ("direct", data, "direct"),
                    ("joint_late", data, "joint_late"),
                    ("strict_late", src, "joint_late"),
                )
            )
        for kind, sample, mode in cases:
            info = dict(tag=k, source=kind)
            stat, g, d = ledger.details(sample, p, raw, mode=mode)
            proof = oracle.verify(sample, p, raw, mode=mode)
            if k in models:
                control = base.loc[k, "direct"]
            elif kind in ("main", "direct", "joint_late"):
                control = ref.loc[EXTRAS[k], mode]
            else:
                control = None
            if control is not None:
                np.testing.assert_allclose(
                    stat.values, control[e.FIELDS].to_numpy(float), atol=1e-9
                )
            tests.append(dict(**info, **proof))
            if k in extra:
                checks.append(dict(**info, **integrity.prefix(sample, p, mode)))
            annual.extend(ledger.annual(k, g, source=kind))
            if kind in ("strict", "main"):
                for key, table in dict(
                    nav=d["nav"],
                    deals=d["deals"],
                    switches=evidence.swaps(sample, g, d),
                ).items():
                    if len(table):
                        rows[key].append(table.assign(**info))
            summaries.append(dict(**info, **stat.to_dict()))
    outcomes = stress.run_modes(data, {**models, **extra})
    old = publication.combined("scenarios")
    for z in models:
        x = outcomes[outcomes.tag == z].set_index("mode")
        y = old[old.tag == z].set_index("mode").loc[x.index]
        np.testing.assert_allclose(x[e.FIELDS], y[e.FIELDS], atol=1e-9)
    cases = outcomes[outcomes.tag.isin(extra)].reset_index(drop=True)
    return dict(
        **{k: pd.concat(a, ignore_index=True) for k, a in rows.items()},
        scenarios=cases,
        checks=pd.DataFrame(tests),
        prefix=pd.DataFrame(checks),
        annual=pd.DataFrame(annual),
        summary=pd.DataFrame(summaries),
        peaks=peaks(),
        omit=stress.omit(data, extra),
        strict_omit=stress.omit(src, extra),
    )

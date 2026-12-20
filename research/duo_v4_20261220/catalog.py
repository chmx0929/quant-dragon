"""旧基准、原模板、固定资金对照、参数完整记录。只把原均衡作为有补充仓的参照。"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from research.multi_v4_20261220 import checks, tilts

from . import basis as b
from . import separate

SINGLES = (*b.REF, "K", "G", "S2", "Amount", "K15W", "K30W", "K15", "K45")
OLD = (*b.REF, "Original")
ANCHORS = (*OLD, "K", "G", "GK")
CORE = (
    *ANCHORS,
    "WK",
    "W25",
    "G30",
    "K15W",
    "Kpair",
    "size_peak_score",
    "balanced",
    "wide_balanced",
    "size_funded",
    "peak_sr",
    "rolling_balanced",
    "sep_rolling_survive",
)
PROBES = (
    *CORE,
    "WG",
    "S2",
    "Amount",
    "K30W",
    "K15",
    "K45",
    "primary_funded",
    "wide_group_KG",
    "group_WK",
    "group_KG",
    "size_balanced",
    "size_peak_gain",
    "size_peak_sr",
    "sep_branch",
    "sep_deep",
    "sep_pure",
    "sep_span_split",
    "sep_peak_sr",
    "wide_rolling_balanced",
    "size_rolling_balanced",
    "sep_rolling_balanced",
    "frozen_balanced",
    "primary_pressure_all",
    "robust_pressure_all",
    "spanning",
    "WK_five",
    "WK_minvar",
    "WK_inverse",
    "WK_down",
    "WK_momentum",
    "WK_drift",
)
ALIAS = {**b.TAGS, "Original": checks.DUAL, "GK": "NoSide"}


def extend(q, opts, f):
    q = dict(q)
    opts = dict(opts)
    for m in (15, 45):
        q["K" + str(m)] = tilts.apply(
            q["K"]._replace(weight=3), tilts.series(f).index(("amount", 1, m / 100)), f
        )
    for k in ("K15", "K"):
        q["K15W" if k == "K15" else "K30W"] = b.change(q[k], b.shape(q["W"]))
    opts["W25"] = replace(opts["WK"], share=0.25)
    opts["G30"] = replace(opts["GK"], share=0.3)
    opts["Kpair"] = b.Pair(q["K"], q["K15W"])
    assert set(q) == set(SINGLES) and not q.keys() & opts.keys()
    assert set(PROBES) <= set(q) | set(opts) | {"Original"}
    return q, opts


def parts(tag, q, opts):
    if tag == "Original":
        return (q["S2"], q["K"])
    if tag in q:
        return (q[tag],)
    p = opts[tag]
    return p.left, p.right


def names(q, opts):
    return (*q, "Original", *opts)


def moving(tag, opts):
    return tag in opts and isinstance(opts[tag].left, dict)


def policy(q, opts, f):
    rows = []
    for tag in names(q, opts):
        rs = parts(tag, q, opts)
        p = opts.get(tag)
        for d in sorted(rs[0]) if moving(tag, opts) else [0]:
            value = (p.share[d] if d else p.share) if p else 1.0 / len(rs)
            for j, u in enumerate(rs):
                r = u[d] if d else u
                scope, (ref, kind, sign, tilt) = separate.decode(r, f)
                rows.append(
                    dict(
                        tag=tag,
                        effective=d,
                        arm=j,
                        share=value if not j else 1 - value,
                        reset=int(p.reset if p else len(rs) == 2),
                        policy=p.policy if p else "fixed",
                        branch=scope,
                        risk=ref,
                        indicator=kind,
                        direction=sign,
                        strength=tilt,
                        **r._asdict(),
                    )
                )
    return pd.DataFrame(rows)

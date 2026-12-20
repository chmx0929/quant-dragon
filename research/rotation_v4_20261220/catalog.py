"""保存固定、按年沿用、按年重选及事后反证四种路径。每个标签均可从参数表重放。"""

from __future__ import annotations

from time import monotonic

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import reserve

from . import (
    continuation,
    cross,
    extension,
    grid,
    ledger,
    localtest,
    matched,
    reselect,
    storage,
    stress,
    wide,
)
from . import engine as e
from . import rules as r
from .inputs import check

OLD = tuple(r.OLD)
MAIN = (
    *OLD,
    "H10",
    "H75",
    "H0",
    "H20",
    "H_serial",
    "H50",
    "P20",
    "S20",
    "R47",
    "D10",
    "B100",
)
DEEP = (
    *MAIN,
    "H25",
    "H_no_guard",
    "H_no_renew",
    "H_no_mkt",
    "H_no_q",
    "Halone",
    "H_G",
    "H5",
    "H4",
    "H_part",
    "H_unchecked",
    "H_large",
    "H_no_dynamic",
    "B4",
    "C75",
    "P10",
    "R47_serial",
    "D_extend",
    "D_serial_part",
    "R_gain",
    "W_gain",
    "W_sr",
    "T_gain",
    "F_gain",
    "D_sr",
    "Q_part",
    "KK4_part",
    "GK4_part",
    "retry_KK4_failure_walk",
    "retry_GK4_failure_walk",
)
DROPS = (
    *OLD,
    "H10",
    "H75",
    "H0",
    "H20",
    "H_serial",
    "H50",
    "P20",
    "S20",
    "B100",
    "H25",
    "H_no_guard",
    "retry_KK4_failure_walk",
)
EXTRA = (
    *DROPS,
    "D10",
    "R47",
    "W_gain",
    "T_gain",
    "F_gain",
    "D_sr",
    "Halone",
    "H_unchecked",
    "H_G",
)
FOCUS = (
    *OLD,
    "H10",
    "H75",
    "H0",
    "H20",
    "S20",
    "P20",
    "H_serial",
    "H_no_guard",
    "H50",
    "retry_KK4_failure_walk",
)


def extremes():
    # 原价高点、高维高点、极端仓位和较简单的 2 日到期等反例。均为已看过全段的上界。
    z = {
        "R_gain": grid.recover("KK4", "full", 91064),
        "C_sr": cross.recover("KK4", 14378),
        "C_active": cross.recover("KK4", 199983),
        "D_sr": extension.recover("days", 16889),
        "T_gain": extension.recover("days", 34990),
        "F_gain": extension.recover("funds", 80443),
        "Scale_gain": extension.recover("sizing", 50399),
        "Scale_sr": extension.recover("sizing", 41997),
    }
    for group, keys in {
        "independent": {237486: "W_gain"},
        "clock": {258009: "W_sr", 205089: "W_split", 146400: "W_peak"},
    }.items():
        args = wide.make("KK4", group, wide.WIDE)
        for i, tag in keys.items():
            z[tag] = wide.pair(args, i)
        del args
    for g in extension.EXTS:
        table = storage.get("continuation", "peaks")
        row = table[
            (table.group == g)
            & (table.window == "post")
            & (table.kind == "any")
            & (table.how == "middle")
        ].iloc[0]
        z["edge_" + g] = extension.recover(g, int(row.idx))
    return z


def panel(folder):
    key = "three" if folder == "sobol" else "peaks"
    return {key: storage.get(folder, key)}


def groups():
    return {
        "control": r.OLD,
        "mechanism": r.controls(),
        "prototype": extension.stage(),
        "protected": matched.named(),
        "posterior": extremes(),
        "middle": grid.policies(panel("middle"), "middle"),
        "wide": grid.policies(panel("wide")),
        "cross": cross.policies(panel("cross")),
        "sobol": wide.policies(panel("sobol")),
        "local": localtest.policies(panel("local")),
        "continuation": continuation.policies(panel("continuation")),
        "retry": reselect.policies(panel("reselect")),
    }


def from_archive(keys=None):
    frame = storage.get("catalog", "policy")
    if keys:
        frame = frame[frame.tag.isin(keys)]
    plans = r.decode(frame)
    if keys:
        assert set(keys) == set(plans)
        return {k: plans[k] for k in keys}
    return plans


def selection(group, key, p):
    if group in ("control", "mechanism"):
        return "defined"
    if group in ("prototype", "protected", "posterior") or key.endswith("_post"):
        return "posterior"
    if isinstance(p, dict):
        return "member" if "_member" in key else "walk"
    return "freeze"


def portfolios(nav):
    # 三个独立账户只在起点等分，不在年末调回各三分之一，不将三本成交拼成新的胜率。
    rows = []
    for tag in nav:
        if not tag.startswith("wide_") or not tag.endswith("_walk"):
            continue
        stem = tag[:-5]
        path = nav[[tag, stem + "_member1", stem + "_member2"]].mean(axis=1)
        for year, g in [(0, path)] + list(path.groupby(path.index // 10000)):
            i = path.index.get_loc(g.index[0])
            initial = 1.0 if i == 0 else path.iloc[i - 1]
            rows.append(
                dict(
                    tag=stem,
                    year=year,
                    first=g.index[0],
                    last=g.index[-1],
                    **reserve.metrics(g.to_numpy(), initial),
                )
            )
    return pd.DataFrame(rows)


def run(data):
    check()
    t = monotonic()
    lookup = groups()
    policy = {}
    codes = []
    summary = []
    annual = []
    nav = {}
    for section, v in lookup.items():
        for tag, p in v.items():
            assert tag not in policy
            policy[tag] = p
            s, g, _, _ = e.run(data, p)
            g = ledger.record(g)
            years = ledger.annual(tag, g)
            for k in ("gain", "win", "n", "vol", "dd", "sharpe", "worst"):
                np.testing.assert_allclose(years[0][k], s[k], atol=1.0e-9)
            annual.extend(years)
            codes.extend(r.encode(tag, p))
            nav[tag] = g.nav
            summary.append(
                dict(
                    tag=tag,
                    section=section,
                    type=selection(section, tag, p),
                    **s.to_dict(),
                )
            )
        print(section, len(v), round(monotonic() - t, 1), flush=True)
    codes = pd.DataFrame(codes)
    assert r.decode(codes) == policy
    nav = pd.DataFrame(nav)
    assert set(DEEP).union(EXTRA, FOCUS) <= set(policy)
    assert policy["S20"] == policy["retry_KK4_failure_post"]
    chosen = pd.DataFrame(summary)
    # 完全相同路径只计一次，但保留名义标签和参数，便于核对无效分支。
    here = {}
    mapping = []
    for tag in policy:
        key = np.round(nav[tag].values, 11).tobytes()
        mapping.append(here.setdefault(key, tag))
    chosen["same_path_as"] = mapping
    stress_table = stress.run_modes(data, policy)
    cols = e.FIELDS
    np.testing.assert_allclose(
        chosen[cols],
        stress_table.loc[stress_table["mode"] == "matched"]
        .set_index("tag")
        .loc[list(policy), cols],
        atol=1e-9,
    )
    return dict(
        policy=codes,
        overview=chosen,
        annual=pd.DataFrame(annual),
        nav=nav.reset_index(),
        ensemble=portfolios(nav),
        scenarios=stress_table,
    )

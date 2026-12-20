"""研究代表和分组归档。后续反证须先核对原参数与原账户表。"""

from __future__ import annotations

from functools import lru_cache

import pandas as pd

from . import bridge, suite
from . import design as d

PIN = "bc42c13760e04c2a88fc629eeda84fa9232761bbe20fb9d10a5c38a8d77602bc"
GROUPS = ("accounts", "shortlist", "bridge")
FIXED = tuple(
    """S_KK_retain_half_25 S_GK_retain_half_25 S_KK_away_half_25 S_GK_away_half_25
M_KK_main M_GK_main X_KK_main X_GK_main X_KK_one6 X_GK_one6 C_KK_main C_GK_main C_KK_whole C_GK_mixed
F_KK_6_25 F_GK_6_25 F_KK_6_0 F_GK_6_0 F_KK_main F_GK_main F_KK_sharpe_main F_GK_sharpe_main
L_KK_one_reg L_GK_one_reg L_GK_solo_reg L_KK_any_reg L_GK_away_reg L_KK_away_reg
B_KK_atr33_25 B_GK_atr33_25 B_KK_atr50_25 B_GK_atr50_25 B_KK_atr50_0 B_GK_atr50_0
B_KK_atr50_15 B_GK_atr50_15 B_KK_drift_25 B_GK_drift_25 BL_KK_limited_reg BL_GK_limited_reg 
BL_KK_nosix_reg BL_GK_nosix_reg B_KK_driftAtr_25 B_GK_driftAtr_25""".split()
)
MOVING = tuple(
    """Walk_X_KK_main Walk_C_KK_main Walk_M_KK_one6 Walk_M_GK_one6 R_KK_both_w3 R_GK_both_w3
R_KK_both_w5 R_GK_both_w5 R_KK_both_grow R_GK_both_grow BR_KK_best_w3 BR_GK_best_w3 BR_KK_best_w5 BR_GK_best_w5""".split()
)
ALL = (*d.OLD, *FIXED, *MOVING)


def attach(env):
    d.verify("CHECK_PLAN.md", PIN)
    bridge.attach(env)
    assert set(ALL) <= set(d.OLD) | set(env.policy)
    return env


def gather(key, tags=None):
    z = []
    for folder in GROUPS:
        df = suite.table(key, folder)
        if tags is not None:
            df = df[df.tag.isin(tags)].copy()
        z.append(df)
    return pd.concat(z, ignore_index=True)


def split(key, tags=ALL):
    df = gather(key, tags)
    out = {tag: x for tag, x in df.groupby("tag")}
    assert set(out) == set(tags)
    return out


@lru_cache(None)
def overview():
    df = gather("overview")
    assert not df.tag.duplicated().any()
    return df.set_index("tag")

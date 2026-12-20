"""报告固定名单。所有名字都可经决策表和本轮选择表还原。"""

from .joint import single
from .rules import FIXED, REF
from .universe import OLD

ADD = (
    "Protect",
    "PrBoth",
    "PrRatio",
    "Active",
    "Risk",
    "DD62",
    "SideW",
    "Pair",
    "Single",
)
FOCUS = (
    *OLD,
    "Pair",
    "Half",
    "Triple",
    "Four",
    "Protect",
    "joint_Protect",
    "MixSolo",
    "MixTogether",
    "MixAll",
    "MixDelta",
    "MixBestVol",
    "MixRich",
    "RollTogether",
    "MixOnlyD2",
    "MixOnlyW",
    "MixAllD2",
    "Single",
    "SideD2",
    "SideW",
    "Active",
    "WalkActive",
    "WalkSingle",
    "WalkMulti",
    "WalkPrBoth",
    "PrBoth",
    "RollSolo",
    "joint_W",
)


def assemble(first, extra, change, last):
    anchors = {**REF, **{k: {**FIXED, **first, **extra}[k] for k in ADD}}
    q = {**FIXED, **first, **extra, **change, **last}
    for k in (
        "MixAll",
        "MixTogether",
        "MixDelta",
        "MixBestVol",
        "MixRich",
        "joint_Protect",
        "Protect",
        "PrBoth",
        "MixOnlyW",
        "MixOnlyD2",
    ):
        q["Base_" + k] = single(q[k])
    q["ClosedRoll"] = {d: single(r) for d, r in q["RollTogether"].items()}
    return q, anchors

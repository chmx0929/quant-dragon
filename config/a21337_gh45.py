"""A21337 现行 GH45。旧参数仅锁定共用的选股截面和交接原件。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass

from config import a21337 as base


RULE_PROFILE = "a21337_gh45"
VERSION = "gh45"
ALGO = base.ALGO
STATUS = "active"
FIRST_RUN = "20261218"
# 正式首跑的记录摘要不参与参数指纹，避免自引用。
FIRST_SHA = "f0a294d83fb82310b25523887d3edf51a97a049870212b04582ee8441d55abf1"
# 21 日起历史退市整理资格按另封的 Tushare 更名材料修正。属于数据证据，不改变参数。
ELIGIBILITY_SHA = "41405a2a33322487f6e97cfe98fad3de94f3f8ccb502868ccd6cc6ea213d61d7"
EFFECTIVE = "20261221"
MORNING_STOP = "092300"
ORIGIN = base.ORIGIN
HANDOFF_SHA = base.FIRST_REGULAR_SHA
HANDOFF_INPUT_SHA = "e428cf8b420bba6ced49522b47cd69816c7fa4ef9056d109cd1d24dea86322b8"
HANDOFF_MORNING_SHA = "646a5a341b9519bf31b345c83862eb16ba5ba1e7b708eab1a225675313b88feb"
LEADER = base.LEADER.buy
BREAKOUT = base.BREAKOUT.buy
FAST, SLOW = SIDES = ("fast", "slow")
TITLES = {FAST: "快侧", SLOW: "慢侧"}
WINDOW = 12
BUDGET_BP = 5000
REDUCED_BP = 2500
MIN_BP, MAX_BP = 500, 6250
WEIGHT_HIGH, WEIGHT_LOW = 95, 5
ACTIVITY = 20
RANK_SPAN, RANK_MIN = 60, 20
ATR_SHORT, ATR_LONG = 5, 10
ATR_TARGET, SLOPE = 2.5, 0.75
BOARD_LIMIT = 60
HEAT_WINDOW = 5
MOOD = (3, 120)
STRESS = (20, 240)
RANK_MARKET, MIN_MARKET = 240, 80
WEAK = 0.70
QUIET = 0.02
PROTECT = 2
TRAIL = 2
G_THRESHOLD = (40, -10, 25)
H_THRESHOLD = (10, -20)
LIFT_DAYS = 2
FIRST_PART, FIRST_AGE, SECOND_AGE, CHECK_BACK = 80, 4, 5, 3
EPS = 1e-11
POINT_EPS = 1e-9
# M7 需要连续三份 M5。最早一份的 M1 要用 240 个历史观察和 20 日指数涨幅。
PANEL_ROWS = 263
PREHEAT = 22


@dataclass(frozen=True)
class Terms:
    discount: int
    span: int
    extra: int
    lift: int
    tilt: float
    style: str


TERMS = {
    FAST: {
        LEADER: Terms(60, 4, 4, 40, 0.30, "G"),
        BREAKOUT: Terms(40, 3, 6, 40, 0.30, "H"),
    },
    SLOW: {
        LEADER: Terms(60, 7, 0, 25, 0.15, "split"),
        BREAKOUT: Terms(50, 4, 0, 25, 0.15, "fixed"),
    },
}


def parameters():
    return dict(
        version=RULE_PROFILE,
        bridge=[
            base.FINGERPRINT,
            FIRST_RUN,
            EFFECTIVE,
            HANDOFF_SHA,
            HANDOFF_INPUT_SHA,
            HANDOFF_MORNING_SHA,
        ],
        origin=ORIGIN,
        labels=base.SEEDS["labels"],
        entry="original-or-mature-top1,mature-only-budget,no-rotation,no-held-code",
        terms={w: {str(k): asdict(v) for k, v in p.items()} for w, p in TERMS.items()},
        capital=[
            ACTIVITY,
            WEIGHT_HIGH,
            WEIGHT_LOW,
            "M1<0-or-inactive",
            "flat-and-posted-only",
        ],
        market=[
            MOOD,
            STRESS,
            WEAK,
            HEAT_WINDOW,
            BOARD_LIMIT,
            QUIET,
            RANK_MARKET,
            MIN_MARKET,
            "price-ladder-excess-broken-advancement-damage",
            "M1-M2-M4-M5-M7",
            PANEL_ROWS,
            PREHEAT,
        ],
        budget=[
            WINDOW,
            BUDGET_BP,
            REDUCED_BP,
            MIN_BP,
            MAX_BP,
            ATR_SHORT,
            ATR_LONG,
            ATR_TARGET,
            SLOPE,
            RANK_SPAN,
            RANK_MIN,
            "closed-by-wallet-branch",
            "round-even-2500",
            "cold-confirmed-only",
        ],
        exit=[
            G_THRESHOLD,
            H_THRESHOLD,
            PROTECT,
            TRAIL,
            FIRST_PART,
            FIRST_AGE,
            SECOND_AGE,
            CHECK_BACK,
            LIFT_DAYS,
            "H2-H12-adj-closes",
            "persistent-per-piece",
        ],
        execution=[
            "T+1",
            "through-only",
            "at-bid",
            "verified-auction-or-adverse",
            MORNING_STOP,
        ],
        tolerance=[EPS, POINT_EPS],
    )


PARAMETERS = parameters()
FINGERPRINT = hashlib.sha256(
    json.dumps(PARAMETERS, sort_keys=True).encode()
).hexdigest()[:16]

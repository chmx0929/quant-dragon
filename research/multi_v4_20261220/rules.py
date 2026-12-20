"""策略参数字典。前 7 位在新仓建立前冻结，年度切换不能更改旧仓卖法。"""

from __future__ import annotations

from itertools import product
from typing import NamedTuple

import numpy as np

from .universe import ACT, RISK

FILTER = (
    "all",
    "other_branch",
    "gap2",
    "gap4",
    "green",
    "due",
    "low20",
    "low60",
    "outsideK",
    "notWeak",
    "greenOrDue",
    "firstRed",
    "near",
    "nonpos20",
    "redOrDue",
    "leader",
    "breakout",
    "notDue",
    "lessRisk",
    "notweakAndGap",
    "kRecover",
    "kOrDue",
    "weakRecover",
    "weakOrDue",
    "lateRed",
    "gap3",
    "redLow",
    "redLeader",
    "redSafe",
    "redRecover",
    "redBreak",
    "nearClean",
    "redGap2",
    "earlyRed",
    "redCurrentK",
    "dueBreak",
)
SCENES = (
    "matched",
    "direct",
    "five",
    "three",
    "eight",
    "onecent",
    "tick",
    "late",
    "floor",
    "adverse",
    "joint",
    "fiveKnown",
    "directFive",
    "onlyOpen",
    "lateAll",
    "strictOpen",
)
STRESS = ("matched", "direct", "five")
# 补充仓的独立限价（额外基点）、两支持有期限、统一追踪、到期提价与天数。0 沿用原价和原卖法。
SIDE = (
    (0, 0, 0, 0, 0, 0),
    (0, 2, 2, 3, 0, 0),
    (0, 3, 3, 3, 25, 2),
    (0, 4, 4, 3, 25, 2),
    (10, 6, 4, 2, 25, 2),
    (20, 3, 3, 3, 0, 0),
    (30, 6, 4, 3, 25, 2),
    (0, 1, 1, 0, 0, 0),
    (0, 6, 4, 3, 40, 2),
    (0, 2, 2, 0, 0, 0),
    (0, 2, 2, 3, 25, 2),
    (10, 2, 2, 3, 0, 0),
    (20, 2, 2, 3, 0, 0),
    (0, 3, 3, 3, 0, 0),
    (0, 2, 2, 2, 0, 0),
    (0, 4, 4, 0, 0, 0),
)


class Rule(NamedTuple):
    la: int = 0
    br: int = 0
    life_l: int = 6
    life_b: int = 4
    trail: int = 3
    lift: int = 25
    wait: int = 2
    gate: int = 0
    weight: int = 1
    rooms: int = 1
    base: float = 0.5
    cap: float = 0.625
    addon: float = 1.0
    test: int = 0
    record: int = 12
    minsize: float = 0.05
    factor: float = 1.0
    addon_cut: float = 0.0
    gross_guard: float = 0.0
    priority: int = 0
    secondary: int = 0
    second_gate: int = -1

    def human(self):
        r = self._asdict()
        r.update(gate=ACT[self.gate], weight=RISK[self.weight], test=FILTER[self.test])
        return r


D2 = Rule()
SAFETY = Rule(br=20, life_b=3, lift=40, weight=3)
REF = dict(
    v4=Rule(gate=3, weight=0, lift=0, wait=0),
    S=Rule(gate=4),
    D2=D2,
    W=Rule(la=10, br=10, trail=2, gate=1, weight=2),
    A=Rule(weight=2),
    Safety=SAFETY,
)
PRIME = D2._replace(rooms=2, base=0.375)
FIXED = dict(
    **REF,
    Pair=PRIME,
    Half=D2._replace(rooms=2, cap=1),
    Triple=D2._replace(rooms=3, base=0.30, cap=0.75),
    Four=D2._replace(rooms=4, base=0.25, cap=1),
)
TICKS = ((0, 10, 20), (0, 10, 20), (5, 6, 7), (3, 4, 5), (0, 2, 3), (0, 25, 40))
QUOTES = tuple((*p, 2 if p[-1] else 0) for p in product(*TICKS))
SETS = (
    (1, 0.375, 0.625, 1.0),
    (1, 0.50, 0.625, 1.0),
    (2, 0.375, 0.625, 1.0),
    (2, 0.50, 0.625, 0.50),
    (2, 0.50, 0.75, 0.50),
    (2, 0.50, 1.0, 1.0),
    (3, 0.30, 0.75, 1.0),
    (4, 0.25, 1.0, 1.0),
)
GUARDS = tuple(range(10))
POLICIES = tuple((*s, f) for s in SETS for f in (GUARDS if s[0] > 1 else (0,)))
ALLOC = tuple(product(range(3), range(len(RISK)), range(len(POLICIES))))
NQ = len(QUOTES)
NA = len(ALLOC)
SIZE = NA * NQ


def unpack(i):
    a, p = divmod(int(i), NQ)
    g, r, k = ALLOC[a]
    return Rule(*QUOTES[p], g, r, *POLICIES[k])


def pack(r):
    return NQ * ALLOC.index((r.gate, r.weight, POLICIES.index(r[9:14]))) + QUOTES.index(
        r[:7]
    )


def space():
    a = np.array([Rule(*QUOTES[0], g, r, *POLICIES[k]) for g, r, k in ALLOC], float)
    grid = np.repeat(a, NQ, axis=0)
    grid[:, :7] = np.tile(np.array(QUOTES), (NA, 1))
    assert tuple(grid[pack(PRIME)]) == PRIME
    return grid

"""参数均可在开单时固定，收盘后判定是否出现下一交易日的卖出义务。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from research.duo_v4_20261220 import basis as b
from research.duo_v4_20261220 import catalog, defense, suite
from research.multi_v4_20261220.rules import SCENES

HERE = Path(__file__).resolve().parent
PIN = "c79988bca233bee432972fcfd4faf52900ffb9b9dea8b7515ee8b0f2101a8047"
OLD = ("v4", "W", "K15W", "Original", "H_Kpair", "Four_H_Kpair", "Four_H_G50")
ARMS = ("HK", "HK15W", "G", "W", "K15W", "v4", "K")
FAMILY = {"KK": (0, 1), "GK": (2, 0)}
QUOTES = {
    "K": (50, 20, 3, 2, 40, 2),
    "W": (60, 10, 4, 2, 25, 2),
    "G": (50, 0, 4, 3, 25, 2),
}
TERMS = range(4, 10)
METHODS = ("matched", "direct", "five", "joint", "late", "omit")
WEIGHTS = tuple(
    [(i, 0) for i in range(5, 100, 5)] + [(50, d) for d in (-25, -15, 15, 25)]
)
# only the investor's cash allocation. The two component buy budgets are computed independently.
DATES = b.WINDOWS


def verify(name="PLAN.md", pin=PIN):
    assert (
        __debug__
        and sha256((HERE / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        == pin
    )


def prepare(a, f):
    verify()
    q = b.inputs()
    q, opts = catalog.extend(q, suite.configurations(q), f)
    data, allrules = defense.reduce(a, q, a.meta.S_cut.to_numpy(bool))
    opts.update(defense.simple(allrules))
    t = data.tape
    p = [allrules[k] for k in ARMS]
    assert all(r[9:] == q["W"][9:] for r in p)
    budget = np.ascontiguousarray(t.budget[[r.gate for r in p], [r.weight for r in p]])[
        None, :, :
    ]
    small = t._replace(budget=budget)
    for arm in range(3):
        r = p[arm]
        assert template(arm, ("K", "W", "G")[arm])[1:8] == (
            r.la + 50,
            r.br,
            r.life_l,
            r.life_b,
            r.trail,
            r.lift,
            r.wait,
        )
    return small, data, q, opts


def history(t, n=4):
    until = np.r_[0, (t.code >= 0).cumsum()]
    i = np.arange(len(t.day))
    return np.where(until[i] > until[np.maximum(0, i - n)], 1, -1)


def atr(t):
    # Percent of each day's unadjusted reference price. A missing window disables ATR triggers.
    a = np.zeros(len(t.day))
    for i in np.flatnonzero(t.code >= 0):
        if i < 9:
            continue
        bar = t.bars[i - 9 : i + 1, t.code[i], :5]
        if (bar > 0).all():
            ref = bar[:, 0]
            a[i] = 100 * np.mean(
                (np.maximum(ref, bar[:, 2]) - np.minimum(ref, bar[:, 3])) / ref
            )
    return a


class Leg(NamedTuple):
    arm: int
    leader: int = 50  # total discount bp
    breakout: int = 20
    life: int = 6
    life_b: int = 3
    trail_b: int = 2
    lift: int = 40
    wait: int = 2
    stop: float = 0  # whole exits, percentage points or ATR multiples
    take: float = 0
    lock: float = (
        0  # highest adjusted CLOSE must reach this gain before pull or breakeven
    )
    pull: float = 0
    scaled: int = 0
    first: int = 0  # first tranche in percent of ORIGINAL shares
    day1: int = 0
    win1: float = 0
    loss1: float = 0
    second: int = 0
    day2: int = 0
    state: int = 0  # 1 extend while up, 2 shorten on red, 3 protect cost
    where: int = 0  # 0 leaders, 1 both, 2 breakouts only
    win2: float = 0
    time_lift: int = 0  # by default the first timed slices have no markup
    clock: int = 0
    start: int = 0
    lookback: int = 0
    clock_lift: int = 0


def original_fields(p):
    """网格与分支报价表只含第一轮规定的字段，后续时钟用扩展表。"""
    assert not any(p[23:])
    return dict(zip(Leg._fields[:23], p[:23], strict=True))


def template(arm, name, life=6):
    la, br, n, tr, up, days = QUOTES[name]
    return Leg(arm, la, br, life, n, tr, up, days)


def check(p):
    assert p.arm < len(ARMS) and p.arm >= 0 and p.life > 0 and p.life_b > 0
    assert min(p) >= 0 and p.first + p.second < 100 and p.state <= 3 and p.where <= 2
    assert p.scaled in (0, 1) and p.time_lift in (0, 1)
    assert p.clock in range(11) and bool(p.clock) == bool(p.start)
    assert not p.clock or p.lookback > 0
    assert bool(p.first) == bool(p.day1 or p.win1 or p.loss1 or p.clock == 8)
    if p.clock >= 8:
        assert not any((p.day1, p.win1, p.loss1, p.second, p.where))
    assert bool(p.second) == bool(p.day2 or p.win2) and (not p.second or p.first)
    assert not p.lock or p.pull or p.state == 3
    return p


def scheduled(p):
    """领涨明文预定的日期。强势延期和收盘退出另按实际触发日审计。"""
    return {p.life} | ({p.day1, p.day2} - {0} if p.where != 2 else set())


@dataclass(frozen=True)
class Pair:
    left: Leg
    right: Leg
    middle: int = 50
    shift: int = 0
    span: int = 4

    def __post_init__(self):
        check(self.left)
        check(self.right)
        assert abs(self.shift) < min(self.middle, 100 - self.middle) and self.span >= 1


def baseline(key, left=6, right=6):
    a, c = FAMILY[key]
    return Pair(
        template(a, ("K", "W", "G")[a], left),
        template(c, ("K", "W", "G")[c], right),
        50,
        -25 if key == "KK" else 25,
    )


def models(n):
    return {
        "fixed": {},
        "stop4": dict(stop=4),
        "stop7": dict(stop=7),
        "profit10": dict(take=10),
        "profit18": dict(take=18),
        "box": dict(stop=5, take=12),
        "trail4": dict(pull=4),
        "trail7": dict(pull=7),
        "lock": dict(lock=6, pull=3),
        "run": dict(lock=10, pull=5, stop=6),
        "even": dict(lock=5, state=3),
        "atr": dict(stop=1.25, lock=1, pull=0.75, scaled=1),
        "atrbox": dict(stop=1, take=2, scaled=1),
        "green": dict(state=1),
        "weak": dict(state=2),
        "day2": dict(day1=2, first=50, time_lift=1),
        "twice": dict(day1=n - 2, first=50),
        "thirds": dict(day1=n - 3, day2=n - 1, first=33, second=34),
        "quarter": dict(day1=n - 1, first=25),
        "front": dict(day1=n - 1, first=75),
        "half5": dict(win1=5, first=50),
        "half10": dict(win1=10, first=50),
        "halfDown": dict(loss1=4, first=50),
        "reduce": dict(win1=8, loss1=4, first=50),
        "ladder": dict(win1=5, win2=10, first=33, second=34),
        "mixed": dict(win1=8, loss1=4, first=50, day1=n - 1, stop=7),
        "trailing": dict(win1=6, first=50, lock=8, pull=4, stop=6),
        "atrHalf": dict(win1=1.5, loss1=1, first=50, stop=2, scaled=1),
        "both": dict(win1=6, loss1=4, first=50, where=1),
        "early": dict(day1=2, first=50, where=1, pull=6),
    }


def design():
    meta = list(product(QUOTES, models(6), TERMS))
    pool = [
        check(template(arm, k, n)._replace(**models(n)[model]))
        for arm in range(3)
        for k, model, n in meta
    ]
    assert len(set(pool)) == len(pool)
    catalog = pd.DataFrame(
        [
            dict(idx=i, quote=k, model=m, name=ARMS[p.arm], **original_fields(p))
            for i, p in enumerate(pool)
            for k, m, _ in [meta[i % len(meta)]]
        ]
    )
    return catalog, pool


def encode(policy, tag):
    out = []
    for day, p in policy.items() if isinstance(policy, dict) else [(0, policy)]:
        for side, model in enumerate((p.left, p.right)):
            out.append(
                dict(
                    tag=tag,
                    effective=day,
                    side=side,
                    middle=p.middle,
                    shift=p.shift,
                    span=p.span,
                    name=ARMS[model.arm],
                    **model._asdict(),
                )
            )
    return out


def clocks(t, policy):
    items = sorted(policy.items()) if isinstance(policy, dict) else [(0, policy)]
    dates = [k for k, v in items]
    loc = np.searchsorted(dates, t.day, side="right") - 1
    ix = loc.clip(0)
    values = [p for _, p in items]
    left = np.array([p.left for p in values], float)
    right = np.array([p.right for p in values], float)
    weights = np.zeros(len(t.day))
    for j, p in enumerate(values):
        choice = ix == j
        weights[choice] = (p.middle + p.shift * history(t, p.span)[choice]) / 100
    return left, right, loc.astype(np.int32), weights


def scene(mode):
    if mode == "joint_late":
        return SCENES.index("joint"), 1
    return SCENES.index(mode), int(mode in ("late", "lateAll"))

"""双单仓组合的固定模板、窗口和训练规则。上轮回报不能用来初始化本轮账户。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

import numpy as np

from research.multi_v4_20261220 import checks, joint, priority, tilts, timing, universe
from research.multi_v4_20261220.rules import QUOTES, REF, Rule
from research.multi_v4_20261220.universe import MAIN, G, R

HERE = Path(__file__).resolve().parent
BASE = HERE.parents[1]
FRONT = ("W", "K", "G")
TAGS = {
    **{k: k for k in REF},
    "K": "MixSolo",
    "G": "Base_MixAll",
    "S2": "MixAll",
    "Amount": "Base_joint_Protect",
}
WINDOWS = {
    "early": (20170101, 20230101),
    "post24": (G, 20250101),
    "post25": (G, 20260101),
    "reg": (G, 0),
    "long": (MAIN, 0),
    "recent": (R, 0),
}
EFFECTIVE = {"early": G, "post24": 20250101, "post25": 20260101}
MODES = ("matched", "direct", "five")
SHARES = np.arange(1, 10, dtype=float) / 10
N = len(QUOTES)
PIN = "d5d7b8f4cab9117d559bdef3939a41c2339f61e7cc4572a3c96682526cca4351"


def plan():
    if (
        not __debug__
        or sha256((HERE / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        != PIN
    ):
        raise ValueError("请保留原始约定并启用断言")


def inputs():
    """只读原参数，特别是已删除补充仓后的 G，独立验证三种模板。"""
    p = checks.frame("policy")
    p = p[p.effective.eq(0)].set_index("tag")
    q = {
        k: priority.view([p.at[tag, x] for x in Rule._fields])
        for k, tag in TAGS.items()
    }
    assert {k: q[k] for k in REF} == REF and q["G"] == joint.single(q["S2"])
    assert q["K"] == Rule(br=20, life_b=3, lift=40, gate=1, trail=2, weight=1399)
    assert q["G"] == Rule(gate=4, weight=655)
    return q


def rebuild(early=False):
    a = universe.source(early)
    f = tilts.factors(a, early)
    assert tilts.decode(655, f) == ("D2", "gapmin40", 1, 0.3)
    assert tilts.decode(1399, f) == ("Safety", "amount", 1, 0.3)
    return tilts.append(a, f), f


def shape(rule):
    return tuple(rule[:7])


def change(r, p):
    return Rule(*p, *r[7:])


def identity(k, q):
    return FRONT.index(k) * N + QUOTES.index(shape(q[k]))


def design(q):
    return [change(q[k], p) for k in FRONT for p in QUOTES]


def block(a, rules):
    # 裁去无关的因子列，保持原预算完全一致。每晚的策略只按当天标签查相应列。
    t, q = timing.slice_rules(a, dict(enumerate(rules)))
    return t, np.array([q[i] for i in range(len(q))], float)


def train(t, name):
    start, end = WINDOWS[name]
    n = t.day.searchsorted(end) if end else len(t.day)
    assert start <= t.day[n - 1] and (not end or t.day[n - 1] < end)
    return timing.short(t, n, physical=True) if end else t, t.day.searchsorted(start)


@dataclass(frozen=True)
class Pair:
    left: Rule | dict
    right: Rule | dict
    share: float | dict = 0.5
    reset: bool = True
    policy: str = "fixed"

    def __post_init__(self):
        assert self.policy == "fixed" or self.reset
        for side in (self.left, self.right):
            for r in side.values() if isinstance(side, dict) else [side]:
                assert r.rooms == 1 and not r.priority and r.secondary == 0
        assert all(
            0 < x < 1
            for x in (
                self.share.values() if isinstance(self.share, dict) else [self.share]
            )
        )


def fixed(q):
    return {name: Pair(q[name[0]], q[name[1]]) for name in ("WK", "WG", "GK")}


def get_pair(ix, rules):
    p, q, w = map(int, ix)
    return Pair(rules[p], rules[q], float(SHARES[w]))


def rolling(raw, freeze=False):
    if freeze:
        return raw["early"]
    return Pair(
        *(
            {d: getattr(raw[k], field) for k, d in EFFECTIVE.items()}
            for field in ("left", "right", "share")
        )
    )

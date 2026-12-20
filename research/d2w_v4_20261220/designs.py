"""D2 只改订单条件与乘数。保持同日首名、风控、T+1 和原 R25 到期判定。"""

from __future__ import annotations

import hashlib
import json
from copy import copy
from itertools import product
from pathlib import Path
from typing import NamedTuple

import numpy as np
import pandas as pd

from research.auction_v4_20261219.balance import weighted
from research.auction_v4_20261219.exposure import scale, stock
from research.auction_v4_20261219.reoffer import policy
from research.ladder_v4_20261220.extension import variant
from research.ladder_v4_20261220.focus import series
from research.ladder_v4_20261220.market import flow
from research.ladder_v4_20261220.parts import masks
from research.ladder_v4_20261220.signals import (
    MAIN as MAIN,
)
from research.ladder_v4_20261220.signals import (
    G as G,
)
from research.ladder_v4_20261220.signals import (
    R as R,
)
from research.ladder_v4_20261220.signals import (
    S,
    Universe,
    V,
    exposure,
)

HERE = Path(__file__).resolve().parent
OLD = HERE.parent / "ladder_v4_20261220"
PIN = "c1a223c7e75bb263732b8812d4f4c666531baf0c39be880821d0ca8c2856f9b4"


def verify():
    assert __debug__
    assert (
        hashlib.sha256(
            (HERE / "PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )


def prior(key, folder="results"):
    file = OLD / folder / (key + ".csv")
    raw = file.read_bytes().replace(b"\r\n", b"\n")
    sha = json.loads((file.parent / "manifest.json").read_bytes())[file.name]["sha256"]
    assert hashlib.sha256(raw).hexdigest() == sha
    return pd.read_csv(file, encoding="utf-8-sig")


class Rule(NamedTuple):
    buy_leader: int = 0
    buy_other: int = 0
    leader: int = 6
    other: int = 4
    trail: int = 3
    bp: int = 25
    wait: int = 2
    length: int = 14
    target: float = 4.0
    slope: float = 0.5
    reserve: float = 1.0


D2 = Rule()
APE = Rule(10, 10, 6, 4, 2, 25, 2, 10, 3.0, 0.75, 1.0)
LA = (0, 5, 10, 15, 20, 25)
BR = LA
LEAD = (4, 5, 6, 7, 8)
BREAK = (3, 4, 5)
TRAIL = (0, 1, 2, 3, 4, 5)
SALES = ((0, 0), *product((10, 20, 25, 30, 40), (1, 2, 3)))
SIZES = (
    *product(
        (5, 7, 10, 14, 20, 30), (2.5, 3.0, 3.5, 4.0, 4.5, 5.0), (0.25, 0.5, 0.75, 1.0)
    ),
    (14, 4.0, 0.0),
)
RESERVE = (0.90, 1.0)
PRICES = tuple((*t, *s) for *t, s in product(LA, BR, LEAD, BREAK, TRAIL, SALES))
WEIGHTS = tuple((*z, rate) for z, rate in product(SIZES, RESERVE))
NW = len(WEIGHTS)
NP = len(PRICES)
NS = NW * NP
assert (NP, NW, NS) == (51840, 290, 15033600)
FIXED = ("D2", "A", "P", "E", "AP", "AE", "PE", "APE")
NAMES = (V, S, "D2", "W", *FIXED[1:])


def spec(tag):
    assert tag in FIXED
    p = APE if "P" in tag else D2
    e = APE if "E" in tag else D2
    a = APE if "A" in tag else D2
    return Rule(*p[:2], *e[2:7], *a[7:])


def decode(i):
    t, z = divmod(int(i), NW)
    return Rule(*PRICES[t], *WEIGHTS[z])


def encode(r):
    return PRICES.index(r[:7]) * NW + WEIGHTS.index(r[7:])


def codes():
    return {k: encode(spec(k)) for k in FIXED}


def old_w(u):
    return variant(
        u,
        pd.Series(
            dict(
                strategy="K",
                leader=6,
                other=4,
                trail=2,
                discount=10,
                bp=25,
                wait=2,
                length=10,
                target=3.0,
                slope=0.75,
                reserve=1.0,
            )
        ),
    )


class Lab:
    def __init__(self, u):
        verify()
        self.u = u
        self.a = u.books["strength"]
        self.days = u.days
        self.mask = masks(u)["D2"]
        self.atr = {14: u.atr["strength"]}
        self.first = u.first
        self.main = self.days[0] >= 20170101

    @classmethod
    def from_panel(cls, p, early=False):
        return cls(Universe(flow(p), early))

    def budget(self, size, flag=None, keep=0.5):
        length, target, slope, reserve = size
        if length not in self.atr:
            # 单日标准差没有定义。边界实验只需要真实波幅，独立计算单日值。
            if length == 1:
                out = np.full(len(self.days), np.nan)
                for i in np.flatnonzero(
                    (self.a.p[:, 0] != 0) & (self.days >= 20110101)
                ):
                    v = self.a.x.bars
                    j, k = v.index[abs(int(self.a.p[i, 0]))]
                    assert v.sessions[j] == self.days[i]
                    ref, op, hi, lo, close = v.values[j, k, :5]
                    if min(ref, op, lo, close) > 0 and hi >= lo:
                        out[i] = 100.0 * (max(ref, hi) - min(ref, lo)) / ref
                self.atr[length] = out
            else:
                self.atr[length] = stock(self.a, length)[0].atr.to_numpy()
        value = exposure(self.atr[length], target, slope, reserve)
        return scale(value * (1 - (1 - keep) * (self.mask if flag is None else flag)))

    def make(self, r, *, flag=None, keep=0.5, skip=False):
        a = copy(self.a)
        p = a.p = self.a.p.copy()
        lead = p[:, 0] > 0
        other = p[:, 0] < 0
        p[lead, 1] -= r.buy_leader
        p[other, 1] -= r.buy_other
        p[lead, 2] = r.leader
        p[other, 2] = r.other
        p[other, 3] = r.trail
        if skip:
            p[flag if flag is not None else self.mask, 0] = 0
            keep = 1.0
        k = self.budget(r[7:], flag, keep)
        return a, (weighted(a, k), policy(r.bp, r.wait), k)

    def fixed(self):
        u = self.u
        q = {V: u.q[V], S: u.q[S], "W": old_w(u)}
        q.update({k: self.make(spec(k)) for k in FIXED})
        compare = u.make("strength", keep=50, custom=self.mask)
        np.testing.assert_array_equal(q["D2"][1][0].p, compare[1][0].p)
        compare = self.make(APE, flag=series(u, "K"), skip=True)
        for r, z in zip(
            [q["W"][1][0].p, q["W"][1][1], q["W"][1][2]],
            [compare[1][0].p, compare[1][1], compare[1][2]],
            strict=True,
        ):
            ix = self.a.p[:, 0] != 0
            if len(r) == len(ix):
                r = r[ix]
                z = z[ix]
            np.testing.assert_allclose(r, z, atol=1e-13, rtol=0)
        return {k: q[k] for k in NAMES}

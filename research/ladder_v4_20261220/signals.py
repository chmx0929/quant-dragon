"""市场门、可解释的风险条件及原 S 去高板后的固定预算。所有信号都是当日收盘值。"""

from __future__ import annotations

from copy import copy
from itertools import product
import numpy as np
import pandas as pd

from research.regime_v4_20261219.policies import core
from research.auction_v4_20261219.exposure import stock, scale
from research.auction_v4_20261219.balance import weighted
from research.auction_v4_20261219.single import R25, strategies
from research.board_v4_20261220.accounts import MAIN, H, V, init
from research.board_v4_20261220.smooth import add
from .market import Tape, CORE, SIGN

G = 20230410
R = 20250116
S = "half_steady"
B = "steady"
GATES = ("original", "omit", "layers", "strength")
RATES = (75, 50, 25, 0)
WINDOWS = (1, 3, 5, 10, 20)
HISTORY = (60, 120, 240)
LIMITS = (60, 70, 80)
CENTER = (3, 120, 70)
ANCHOR = ("vote_weak", "vote_strong", "crowd", "mean_weak")


def mood(m, jump, weight=0.15):
    """复用原情绪前三项的次序和浮点取整。jump 为 0~1，缺失时去掉整个高度项。"""

    def unit(x, lower, h):
        return min(100.0, max(0.0, (x - lower) / (h - lower) * 100.0))

    scores = []
    for u, d, c, z, j in zip(m.up, m.down, m["count"], m.broken, jump, strict=True):
        assert u + d > 0
        q = [(unit(u / (u + d), 0.3, 0.7), 0.4), (unit(c, 10, 110), 0.25)]
        if c + z:
            q.append((unit(c / (c + z), 0.35, 0.9), 0.2))
        if np.isfinite(j):
            # 其余三项保持 40:25:20。中心权重沿用先前的浮点操作顺序。
            share = 0.15 if weight == 0.15 else weight / (1.0 - weight) * 0.85
            q.append((100.0 * j, share))
        scores.append(round(sum(x * w for x, w in q) / sum(w for x, w in q)))
    return np.array(scores, dtype=int)


def ratings(m, tape):
    x = tape.state(*CENTER[:2])
    return {
        "original": m.score.to_numpy().astype(int),
        "omit": mood(m, np.full(len(m), np.nan)),
        "layers": mood(m, 1 - x[:, 0]),
        "strength": mood(m, 1 - np.mean(x, axis=1)),
    }


def conditions(tape, w, h, level, keys=CORE):
    """方向由 weak 确定。票数相同时用包含端点的条件；资料不足禁止该多指标动作。"""
    x = tape.state(w, h, keys)
    valid = np.isfinite(x).all(axis=1)
    a = level / 100
    weak = x + 1e-12 >= a
    strong = 1 - x + 1e-12 >= a
    r = {}
    for key in SIGN:
        v = tape.weak(key, w, h)
        r[key + "_weak"] = v + 1e-12 >= a
        r[key + "_strong"] = 1 - v + 1e-12 >= a
    for name, v in [("weak", x), ("strong", 1 - x)]:
        hit = v + 1e-12 >= a
        r["vote_" + name] = valid & (hit.sum(axis=1) >= 3)
        r["mean_" + name] = valid & (v.mean(axis=1) + 1e-12 >= a)
        r["follow_" + name] = valid & (v[:, 1:].mean(axis=1) + 1e-12 >= a)
        r["relay_" + name] = valid & (hit[:, [0, 3, 4]].sum(axis=1) >= 2)
        r["money_" + name] = valid & (hit[:, [1, 2, 4]].sum(axis=1) >= 2)
    prev = 1 - tape.weak(keys[0], 5, h)
    crowded = pd.Series(prev).shift(1).rolling(10).max().to_numpy() + 1e-12 >= a
    fading = weak[:, 1:].sum(axis=1) >= 2
    r["crowd"] = valid & crowded & fading
    r["fade"] = valid & crowded & weak[:, 0] & fading
    r["split"] = valid & strong[:, 0] & fading
    r["fail"] = valid & weak[:, 3] & (weak[:, 1] | weak[:, 4])
    r["waste"] = valid & weak[:, 2] & (weak[:, 1] | weak[:, 4])
    r["broken_high"] = valid & weak[:, 4] & (weak[:, 2] | weak[:, 3])
    r["exhaust"] = valid & strong[:, 0] & (strong[:, 3] | strong[:, 1])
    r["surge"] = valid & crowded & (strong[:, 1:].sum(axis=1) >= 3)
    return r


def factor(a, length=14, target=4.0, slope=0.5, reserve=1.0):
    atr = stock(a, length)[0].atr.to_numpy()
    return exposure(atr, target, slope, reserve), atr


def exposure(atr, target, slope, reserve):
    norm = np.where(np.isfinite(atr), np.clip(atr / target, 0.5, 1.5), 1.0)
    return scale(np.minimum(1.25, 1.0 + slope * (norm - 1)) * reserve)


def adapt(a, amount, keep, flag, discount=0):
    """keep 是百分数。零保留时在选股日跳过且不占用后面买卖日。"""
    b = copy(a)
    b.p = a.p.copy()
    if keep == 0:
        b.p[np.asarray(flag, bool), 0] = 0
        k = amount
    else:
        k = scale(amount * (1.0 - (1.0 - keep / 100.0) * flag))
    if discount:
        b.p[:, 1] -= discount
    return b, (weighted(b, k), R25, k)


class Universe:
    def __init__(self, df, early=False, shared=None):
        if shared is None:
            a, q = init(early)
            q[B] = (a, strategies(a, 20110101 if early else MAIN)[B])
            add(a, q)
        else:
            a, q = shared
        self.a = a
        self.q = q
        self.days = a.days
        assert np.array_equal(df.index.values, self.days)
        self.df = df
        self.tape = Tape(df)
        self.m = a.x.frame
        self.ratings = ratings(self.m, self.tape)
        self.books = {}
        self.budgets = {}
        self.atr = {}
        for key, score in self.ratings.items():
            ag = (score >= 70) & (self.m["count"].to_numpy() >= 80)
            self.prepare(key, ag)
        np.testing.assert_array_equal(self.books["original"].p, a.p)
        np.testing.assert_allclose(
            self.budgets["original"], q[B][1][2], rtol=0, atol=1e-12
        )
        self.rules = {}
        self.first = 20110101 if early else 20170101

    def prepare(self, key, gate):
        b = copy(self.a)
        b.p = core(b.x, ag=gate)
        self.books[key] = b
        self.budgets[key], self.atr[key] = factor(b)

    def flags(self, cond, w=3, h=120, cut=70):
        if cond == "none":
            return np.zeros(len(self.days), bool)
        if (w, h, cut) not in self.rules:
            self.rules[w, h, cut] = conditions(self.tape, w, h, cut)
        return self.rules[w, h, cut][cond]

    def make(
        self,
        gate,
        cond="none",
        keep=100,
        w=3,
        h=120,
        cut=70,
        *,
        blend=False,
        custom=None,
    ):
        flag = self.flags(cond, w, h, cut) if custom is None else custom
        if blend and cond != "none":
            assert keep > 0
            flag = np.mean(
                [self.flags(cond, *u) for u in product(WINDOWS, HISTORY, LIMITS)],
                axis=0,
            )
        return adapt(self.books[gate], self.budgets[gate], keep, flag)

    def prefixes(self, gate, cond, keep):
        return self.make(gate, cond, keep)

    def fixed(self):
        q = {k: self.q[k] for k in (V, H, S, B)}
        for gate in GATES:
            if gate != "original":
                q[gate] = self.make(gate)
            for name in ANCHOR:
                q[gate + "_" + name] = self.make(gate, name, 50)
        return q


def details(universe):
    m = universe.m
    t = universe.tape
    out = universe.df.copy()
    for key in CORE:
        out[key + "_3"] = t.value(key, 3)
        out[key + "_risk"] = t.weak(key, 3, 120)
    for key in ANCHOR:
        out["cut_" + key] = universe.flags(key)
    for name in GATES:
        out["score_" + name] = universe.ratings[name]
        out["first_" + name] = universe.books[name].p[:, 0].astype(int)
    out["eligible_leader"] = m.above20.to_numpy() >= 0.5
    out["up_count"] = m["count"].to_numpy()
    return out.reset_index()

"""同一逐日账户程序扫完整组合。训练部分只取 asof 之前的数据，开放持仓仅计到最后收盘。"""

from __future__ import annotations
from itertools import product
import numpy as np
import pandas as pd
from numba import njit, prange
from research.auction_v4_20261219.guarded import march, EMPTY
from research.auction_v4_20261219.config import MODES
from research.auction_v4_20261219.single import R25
from .signals import GATES, WINDOWS, HISTORY, LIMITS, RATES, CENTER, G, MAIN

LABELS = ["w", "n", "win", "gain", "dd", "score", "cuts", "holding"]
GROUP = ["gate", "cond", "keep"]
EPS = 1e-11


@njit(cache=True, parallel=True)
def batch(days, bars, plans, cool, calm, sets, bit, lo, hi, mode, rules, ends):
    n = len(sets)
    v = np.empty((n, 8))
    monthly = np.empty((n, len(ends)))
    for i in prange(n):
        pid, flag, keep, rule, lead, other, trail = sets[i]
        plan = plans[pid].copy()
        left = 1.0 - keep * 0.01
        for t in range(lo, hi):
            if lead > 0:
                if plan[t, 0] > 0:
                    plan[t, 2] = lead
                elif plan[t, 0] < 0:
                    plan[t, 2] = other
                    plan[t, 3] = trail
            if bit[flag, t]:
                if keep == 0:
                    plan[t, 0] = 0
                else:
                    v0 = (
                        np.rint(
                            2500.0 * (plan[t, 6] * 4.0 * (1.0 - left * bit[flag, t]))
                        )
                        / 10000.0
                    )
                    plan[t, 6] = v0
                    plan[t, 5] = 2.0 * v0
        f = march(days, bars, plan, cool, calm, lo, hi, rules[rule], mode, EMPTY)
        win = 0.0
        num = 0.0
        dd = 0.0
        cuts = 0.0
        for t in range(hi - lo):
            win += f[t, 4]
            num += f[t, 3]
            dd = max(dd, f[t, 2])
            if t and f[t, 10] and bit[flag, t + lo - 1]:
                cuts += 1
        gain = f[-1, 0] - 1.0
        score = (
            np.log(f[-1, 0]) * 242.0 / (hi - lo)
            + 0.65 * ((win + 5.0) / (num + 10.0) - 0.5)
            - 0.8 * dd
        )
        v[i, 0] = win
        v[i, 1] = num
        v[i, 2] = win / max(num, 1.0)
        v[i, 3] = gain
        v[i, 4] = dd
        v[i, 5] = score
        v[i, 6] = cuts
        v[i, 7] = f[-1, 6]
        last = 1.0
        for j in range(len(ends)):
            nav = f[ends[j], 0]
            monthly[i, j] = np.log(nav / last)
            last = nav
    return v, monthly


def score(f):
    return (
        242 * np.log(f.nav.iat[-1]) / len(f)
        + 0.65 * ((f.win.sum() + 5) / (f.sold.sum() + 10) - 0.5)
        - 0.8 * f.drawdown.max()
    )


def pack(universe):
    """plans 仅放原始订单和取整后的 S 常规预算。减仓在 batch 单独二次取整。"""
    p = []
    for gate in GATES:
        b = universe.books[gate]
        raw = b.p.copy()
        raw[:, 5:7] *= universe.budgets[gate][:, None]
        p.append(raw)
    flags = [np.zeros(len(b.days), bool)]
    defs = [("none", 100, *CENTER, 0)]
    for w, h, c in product(WINDOWS, HISTORY, LIMITS):
        universe.flags("crowd", w, h, c)
        for name, mask in universe.rules[w, h, c].items():
            flags.append(mask)
            for keep in RATES:
                defs.append((name, keep, w, h, c, len(flags) - 1))
    specs = []
    items = []
    for i, g in enumerate(GATES):
        for cond, rt, w, h, c, flag in defs:
            specs.append((g, cond, rt, w, h, c))
            items.append((i, flag, rt, 0))
    meta = pd.DataFrame(specs, columns=GROUP + ["wday", "hday", "cut"])
    return (
        meta,
        np.array(p),
        np.array(flags),
        np.array(items, np.int32),
        np.array([R25], float),
    )


class Scan:
    def __init__(self, universe, config=None):
        self.u = universe
        self.a = a = universe.a
        self.days = a.days
        self.meta, self.plans, self.bit, self.sets, self.rules = (
            pack(universe) if config is None else config
        )
        if self.sets.shape[1] == 4:
            self.sets = np.pad(self.sets, ((0, 0), (0, 3)))
        self.results = {}
        self.paths = {}

    def evaluate(self, start, stop=0, mode="matched", months=False):
        stamp = (int(start), int(stop), mode)
        if stamp in self.results and (not months or stamp in self.paths):
            return self.results[stamp]
        lo, hi = self.days.searchsorted([start, stop or 20990101])
        assert hi > lo
        dates = self.days[lo:hi]
        ends = (
            np.r_[np.flatnonzero(np.diff(dates // 100)), len(dates) - 1]
            if months
            else np.empty(0, int)
        )
        m, y = batch(
            self.days,
            self.a.x.bars,
            self.plans,
            self.a.cool,
            self.a.calm,
            self.sets,
            self.bit,
            lo,
            hi,
            MODES.index(mode),
            self.rules,
            ends,
        )
        assert np.isfinite(m).all()
        self.results[stamp] = pd.DataFrame(m, columns=LABELS)
        if months:
            np.testing.assert_allclose(y.sum(axis=1), np.log1p(m[:, 3]), atol=2e-11)
            self.paths[stamp] = y
        return self.results[stamp]

    def diff(self, start, stop):
        z = []
        for m in ("matched", "direct"):
            q = self.evaluate(start, stop, m)
            v = q.score.to_numpy()
            z.append(v - v[0])
        return np.minimum(*z)

    def calibrate(self, periods):
        assert abs(sum(w for _, _, w in periods) - 1) < 1e-9
        combined = sum(self.diff(start, end) * weight for start, end, weight in periods)
        meta = self.meta.copy()
        meta["value"] = combined
        h = meta.groupby(GROUP, sort=False)
        table = h.value.agg(n="size", lower="min", median="median", upper="max")
        table["q25"] = h.value.quantile(0.25)
        table["q75"] = h.value.quantile(0.75)
        table["agg"] = ((table.q25 + table["median"]) * 0.5).round(11)
        center = meta[
            (meta.wday == 3) & (meta.hday == 120) & (meta.cut == 70)
        ].set_index(GROUP)
        table["center"] = center.value
        table["pos"] = (meta.value > EPS).groupby([meta[k] for k in GROUP]).mean()
        table = table.reset_index()
        table["source"] = table.gate.map(
            dict(zip(GATES, range(len(GATES)), strict=True))
        )
        return table.sort_values(
            ["agg", "keep", "source", "cond"],
            ascending=[False, False, True, True],
            kind="stable",
        ).reset_index(drop=True)

    def proposals(self, which):
        if which == "fixed":
            return self.calibrate(
                [
                    (20170101, 20200101, 0.25),
                    (MAIN, 20230101, 0.25),
                    (20170101, 20230101, 0.5),
                ]
            )
        mode, y = which
        assert y >= 2024
        stop = 10000 * y + 101
        if mode == "expand":
            return self.calibrate([(20170101, stop, 0.5), (stop - 30000, stop, 0.5)])
        assert mode == "post"
        if self.days.searchsorted(stop) - self.days.searchsorted(G) < 360:
            return pd.DataFrame(
                [dict(gate="original", cond="none", keep=100, agg=0.0, center=0.0)]
            )
        return self.calibrate([(G, stop, 1.0)])

    def row(self, idx):
        r = self.meta.loc[idx]
        return self.u.make(r.gate, r.cond, r.keep, r.wday, r.hday, r.cut)

    def test(self):
        from research.board_v4_20261220.accounts import brief

        rng = np.random.default_rng(62131)
        for t, z in self.results.items():
            if t[:2] not in [(MAIN, 0), (G, 0), (20170101, 20230101), (G, 20260101)]:
                continue
            indexes = np.unique(
                np.r_[0, rng.choice(len(z), 40, replace=False), z.score.idxmax()]
            )
            for i in indexes:
                b = brief(self.row(i), t[0], t[2], t[1] or None)
                np.testing.assert_allclose(
                    z.loc[i, LABELS[:6]].to_numpy(),
                    [b[j] for j in LABELS[:6]],
                    atol=1e-11,
                    rtol=1e-11,
                )


def pick(table, mode="soft"):
    yes = table.keep.gt(0) if mode != "skip" else table.keep.eq(0)
    if mode in ("active", "replace"):
        yes &= table.cond.ne("none")
    if mode == "replace":
        yes &= table.gate.ne("original")
    return table[yes].iloc[0]


def fit(u, r, smooth=False):
    return u.make(r.gate, r.cond, r.keep, blend=smooth)


def signed(row):
    return f"{row.gate}+{row.cond}+{int(row.keep)}"


def walk(scan, mode):
    """只改下一张买单。卖出规则相同，跨年记录在同一个逐日状态机内延续。"""
    from copy import copy
    from research.auction_v4_20261219.balance import weighted

    u = scan.u
    base = copy(u.a)
    base.p = u.a.p.copy()
    k = u.budgets["original"].copy()
    rows = []
    for y in range(2023, 2027):
        if mode == "post" and y == 2023:
            r = pd.Series(
                dict(gate="original", cond="none", keep=100, agg=0.0, center=0.0)
            )
        else:
            t = scan.proposals("fixed" if y == 2023 else (mode, y))
            r = pick(t)
        b, (_, _, w) = fit(u, r)
        ix = (u.days // 10000 == y) & (u.days >= G)
        base.p[ix] = b.p[ix]
        k[ix] = w[ix]
        rows.append(
            dict(
                method=mode,
                year=y,
                first=u.days[ix][0],
                cutoff=0
                if (mode == "post" and r.cond == "none" and y < 2025)
                else 20221231
                if y == 2023
                else 10000 * (y - 1) + 1231,
                name=signed(r),
                estimate=r["agg"],
                center=r.center,
            )
        )
    return (base, (weighted(base, k), R25, k)), pd.DataFrame(rows)

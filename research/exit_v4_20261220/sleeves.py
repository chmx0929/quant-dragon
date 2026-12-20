"""保持买卖决策不动，分开检验各侧、两侧相互约束与不同本金分配。"""

from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
from itertools import product

import numpy as np
import pandas as pd
from numba import njit, prange

from research.duo_v4_20261220 import portfolio as po
from research.duo_v4_20261220 import rotation as rt
from research.multi_v4_20261220 import metrics

from . import allpaths as ap
from . import design as d
from . import engine as e
from . import route

PIN = "1251cd8800c939f19c915ee2db5a5a20050c256aeb9a9b3a3ea055708cc91c6e"
WINDOWS = (1, 2, 3, 4, 5, 8, 10, 20)
PCT = range(25, 76, 5)
TRIALS = ("matched", "direct", "five", "joint", "late")
FIELDS = "score gain dd win n sharpe vol multi".split()


@lru_cache(None)
def options():
    # 活跃及稀疏下各自的左侧份额。份额相同时只保留一条，极端固定份额只计算不入选。
    group = (
        [(0, 0, i, i) for i in range(5, 100, 5)]
        + [(0, span, a, b) for span, a, b in product(WINDOWS, PCT, PCT) if a != b]
        + [(m, n, 0, 0) for m, n in product(range(1, 5), (121, 242))]
    )
    assert len(group) == 907 and len(group) == len(set(group))
    labels = [
        po.DYNAMIC[m - 1] + f"_{n}" if m else f"a{a}_q{b}_{n}" if n else f"fixed{a}"
        for m, n, a, b in group
    ]
    adj = np.zeros((len(group), 7), int) - 1
    for i, (m, n, a, b) in enumerate(group):
        if m:
            near = [i, group.index((m, 363 - n, 0, 0))]
        elif n:
            near = [i]
            for x, y in [(a - 5, b), (a + 5, b), (a, b - 5), (a, b + 5)]:
                if x in PCT and y in PCT:
                    near.append(group.index((0, n if x != y else 0, x, y)))
            j = WINDOWS.index(n)
            near.extend(
                group.index((0, WINDOWS[k], a, b))
                for k in [j - 1, j + 1]
                if 0 <= k < len(WINDOWS)
            )
        else:
            near = [i] + [group.index((0, 0, v, v)) for v in [a - 5, a + 5] if v in PCT]
        adj[i, : len(near)] = near
    return group, labels, adj


@njit(cache=True, parallel=True)
def grid(x, y, weights, ym):
    out = np.empty((len(weights), 8))
    for i in prange(len(weights)):
        vals = rt.evaluate(x, y, weights[i], ym)
        for j in range(8):
            out[i, j] = vals[j]
    return out


class Weights:
    def __init__(self, t):
        self.t = t
        self.group, self.labels, self.adj = options()
        self.even = self.labels.index("fixed50")
        freq = {k: d.history(t, k) > 0 for k in WINDOWS}
        self.base = np.stack(
            [
                np.where(freq[n], a, b) * 0.01
                if n and not m
                else np.full(len(t.day), a * 0.01)
                for m, n, a, b in self.group
            ]
        )
        self.fixed = np.array(
            [not m and a == b and a in PCT for m, n, a, b in self.group]
        )
        self.safe = np.array(
            [m > 0 or (a in PCT and b in PCT) for m, n, a, b in self.group]
        )

    def data(self, idx, x, y):
        out = np.ascontiguousarray(self.base[:, idx : idx + len(x)])
        for j in range(len(self.group) - 8, len(self.group)):
            m, n, _, _ = self.group[j]
            out[j] = po.adjust(x, y, out[j], m, n)
        return out

    def scores(self, a):
        relative = a[:, :, 0] - a[:, self.even : self.even + 1, 0]
        score = 0.5 * relative.mean(0) + 0.3 * relative.min(0) + 0.2 * relative[0]
        smooth = np.where(self.adj >= 0, score[self.adj], 0.0).sum(1) / (
            self.adj >= 0
        ).sum(1)
        return score, smooth

    def lookup(self, p):
        return self.group.index(
            (0, p.span if p.shift else 0, p.middle + p.shift, p.middle - p.shift)
        )


def train(env, w, tag, window, book):
    origin, cut = d.b.WINDOWS[window]
    lo, end = env.t.day.searchsorted([origin, cut or 20990101])
    dates = env.t.day[lo:end]
    raw = []
    for scene in TRIALS:
        mode = "directFive" if scene == "joint" and window == "early" else scene
        g, _, x, y = env.pair(tag, origin, mode, cut=cut)
        np.testing.assert_array_equal(g.index, dates)
        weights = w.data(lo, x, y)
        table = grid(x, y, weights, dates // 100)
        used = w.lookup(env.policy[tag])
        np.testing.assert_allclose(
            table[used, [1, 2, 3, 4]],
            [
                g.nav.iloc[-1] - 1,
                g.dd.max(),
                g.won.sum() / max(1, g.sold.sum()),
                g.sold.sum(),
            ],
            atol=1e-10,
        )
        raw.append(table)
    raw = np.array(raw)
    score, smooth = w.scores(raw)
    okay = raw[:, :, 4].min(0) * 242 / len(dates) >= 8
    result = {}
    if window == "reg":
        table = pd.DataFrame(raw[0], columns=FIELDS).assign(
            tag=tag,
            label=w.labels,
            robust=score,
            smoothed=smooth,
            valid=okay,
            safe=w.safe,
            joint_gain=raw[3, :, 1],
            joint_dd=raw[3, :, 2],
            late_gain=raw[4, :, 1],
            late_dd=raw[4, :, 2],
        )
        book["surface"].append(table)
    for kind, eligible, rank in (
        ("fixed", w.fixed, smooth),
        ("all", w.safe, smooth),
        ("peak", w.safe, score),
        ("return", w.safe, raw[0, :, 1]),
        ("risk", w.safe, raw[0, :, 5]),
    ):
        ix = np.flatnonzero(eligible & okay)
        pick = int(ix[np.argmax(rank[ix])]) if len(ix) else w.even
        result[kind] = pick
        book["selected"].append(
            dict(
                tag=tag,
                window=window,
                first=dates[0],
                last=dates[-1],
                kind=kind,
                count=len(ix),
                label=w.labels[pick],
                original=w.labels[used],
                safe=w.safe[pick],
                robust=score[pick],
                smoothed=smooth[pick],
                **dict(zip(FIELDS, raw[0, pick], strict=True)),
            )
        )
    return result


def apply(env, w, tag, picks, book):
    t = env.t
    lo = t.day.searchsorted(d.b.G)
    rule = env.policy[tag]
    dates = t.day[lo:]
    step = np.searchsorted(list(d.b.EFFECTIVE.values()), dates, side="right") - 1
    assert step.min() == 0 and step.max() == 2
    for mode in (*TRIALS, "joint_late"):
        g, _, x, y = env.pair(tag, mode=mode)
        weights = w.data(lo, x, y)
        active = (g.held == 0) & (g.orders > 0)
        selected = dict(
            original=weights[w.lookup(rule)],
            equal=weights[w.even],
            drift=weights[w.even],
        )
        for k in ["fixed", "all"]:
            start = np.array([picks[period][k] for period in d.b.EFFECTIVE])
            selected[k + "_frozen"] = weights[start[0]]
            selected[k + "_walk"] = weights[start[step], np.arange(len(dates))]
            selected[k + "_seen"] = weights[picks["reg"][k]]
        for name, budget in selected.items():
            b, stats, _, _ = combine_path(g, x, y, budget, name != "drift")
            if name == "original":
                np.testing.assert_allclose(b.nav, g.nav, atol=1e-10)
            share = b.left_fraction.to_numpy().copy()
            if name != "drift":
                share[active] = budget[active]
            for row in metrics.years(b):
                book["annual"].append(dict(tag=tag, mode=mode, allocation=name, **row))
            if mode == "matched":
                for j in np.flatnonzero(active):
                    book["resets"].append(
                        dict(
                            tag=tag,
                            allocation=name,
                            day=dates[j],
                            prev=b.left_fraction.iloc[j],
                            left=share[j],
                            delta=abs(share[j] - b.left_fraction.iloc[j]),
                            order_left=x[j, 6],
                            order_right=y[j, 6],
                        )
                    )
        for solo in ("left", "right"):
            q = rule.left if solo == "left" else rule.right
            ledger, _, a, b = env.pair(d.Pair(q, q), mode=mode)
            # 单仓镜像只为合账时归一持股、胜负和预算。另独立重放一路。
            independent = e.track(
                t,
                np.array([q], float),
                np.zeros(1, np.int32),
                lo,
                len(t.day),
                *d.scene(mode),
                e.blank(t),
                env.tr,
                np.zeros(len(t.day), bool),
            )
            np.testing.assert_array_equal(a, b)
            np.testing.assert_array_equal(a, independent)
            np.testing.assert_allclose(ledger.nav, a[:, 0], atol=1e-10)
            ledger["orders"] = a[:, 6]
            ledger["delayed"] = a[:, 8]
            for row in metrics.years(ledger):
                book["annual"].append(dict(tag=tag, mode=mode, allocation=solo, **row))
        exp = (x[:, 24] > 0) | (y[:, 24] > 0)
        both = (x[:, 24] > 0) & (y[:, 24] > 0)
        share = (x[:, 24] == y[:, 24]) & both

        def corr(ix):
            return np.corrcoef(x[ix, 19], y[ix, 19])[0, 1]

        book["overlap"].append(
            dict(
                tag=tag,
                mode=mode,
                days=len(x),
                occupied=exp.sum(),
                both=both.sum(),
                same=share.sum(),
                either_only=(exp & ~both).sum(),
                different=(both & ~share).sum(),
                r_full=corr(np.ones(len(x), bool)),
                r_held=corr(exp),
                r_both=corr(both),
                blocked=g.blocked.sum(),
                left=x[:, 7].sum(),
                right=y[:, 7].sum(),
                common=(x[:, 7] * y[:, 7]).sum(),
                single=((x[:, 7] + y[:, 7]) == 1).sum(),
            )
        )


def combine_path(g, x, y, budget, reset):
    b, stats = e.combine(g.index, x, y, budget, reset=reset)
    e.validate(b, x, y)
    return b, stats, x, y


def explain():
    m = ap.gather("marks", route.TAG)
    m["stage"] = np.select(
        [m.used > 0, (m.release > 0) & (m.remaining > 1e-10), m.release > 0],
        ["buy", "trim", "exit"],
        "hold",
    )
    m["year"] = m.day // 10000
    m["shared"] = m.groupby(["tag", "buy", "symbol"])["wallet"].transform("nunique") > 1
    m = pd.concat([m, m.assign(year=0)], ignore_index=True)
    z = m.groupby(
        ["tag", "year", "leg", "stage", "wallet", "shared"], as_index=False
    ).agg(
        stock_days=("day", "size"),
        days=("day", "nunique"),
        n=("buy", "nunique"),
        change=("change", "sum"),
        growth=("growth", "sum"),
    )
    o = ap.gather("annual", route.TAG)
    o = o[o["mode"].eq("matched") & o.origin.eq(d.b.G)].set_index(["tag", "year"])
    check = z.groupby(["tag", "year"])["growth"].sum()
    np.testing.assert_allclose(check, np.log1p(o.gain.reindex(check.index)), atol=1e-9)
    z["portion"] = z.growth / z.tag.map(ap.overview().log)
    return z


def run(env):
    d.verify("SLEEVES_PLAN.md", PIN)
    route.attach(env)
    w = Weights(env.t)
    book = defaultdict(list)
    tags = [k for k in route.TAG if k in env.policy]
    assert len(tags) == 46
    for i, tag in enumerate(tags):
        if i % 10 == 0:
            print("核对账户", i + 1, tag, flush=True)
        picks = {k: train(env, w, tag, k, book) for k in (*d.b.EFFECTIVE, "reg")}
        apply(env, w, tag, picks, book)
    surface = pd.concat(book.pop("surface"), ignore_index=True)
    data = {k: pd.DataFrame(v) for k, v in book.items()}
    for k, eff in d.b.EFFECTIVE.items():
        assert (data["selected"].query("window==@k")["last"] < eff).all()
    u = (
        data["annual"]
        .query("year==0 and allocation=='original'")
        .set_index(["tag", "mode"])
    )
    a = ap.gather("annual", tags)
    a = a[(a.origin == d.b.G) & (a.year == 0)].set_index(["tag", "mode"])
    overlap = u.index.intersection(a.index)
    assert len(overlap) >= 46 * 5
    fields = ["gain", "dd", "n", "sharpe", "win"]
    np.testing.assert_allclose(
        u.loc[overlap, fields], a.loc[overlap, fields], atol=1e-9
    )
    data.update(surface=surface, contribution=explain())
    return data, {"surface", "resets", "annual", "contribution"}

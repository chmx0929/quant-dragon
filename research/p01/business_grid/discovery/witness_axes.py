"""按单个量价参数重排候选，生成双分支的全部单项扰动。"""

from dataclasses import dataclass
import operator
import numpy as np
import pandas as pd
from numba import njit
from . import (
    decision_set as ds,
    recipes,
    full_tape as ft,
    nested,
    pair_thresholds as pt,
)
from ..settings import require


@dataclass(frozen=True)
class Grid:
    column: str
    comparison: str
    central: float
    near: tuple
    farther: tuple

    def range(self):
        for val in self.near + self.farther:
            if val != self.central:
                yield val, val in self.near

    def calc(self, x, value=None):
        return REL[self.comparison](x, self.central if value is None else value)


REL = {"gt": operator.gt, "lt": operator.lt, "ge": operator.ge, "le": operator.le}
A = (
    Grid(
        "r1", "gt", 0, (-0.1, 0.1, -0.25, 0.25), (-10, -1, -0.5, 0.5, 1, 1.5, 2, 3, 4)
    ),
    Grid("body", "ge", 0, (-0.1, 0.1, -0.25, 0.25), (-30, -1, -0.5, 0.5, 1, 1.5, 2)),
    Grid(
        "location",
        "gt",
        0.55,
        (0.50, 0.525, 0.575, 0.60),
        (-1, 0.30, 0.40, 0.45, 0.65, 0.70, 0.75, 0.80, 0.90),
    ),
    Grid("amount", "ge", 0.7, (0.5, 0.6, 0.8, 0.9), (0, 0.3, 1, 1.2, 1.5, 2, 3, 5)),
    Grid(
        "mv",
        "le",
        800,
        (700, 750, 850, 900),
        (200, 300, 400, 500, 600, 1000, 1200, 1500, 3000, 1e9),
    ),
    Grid("price", "gt", 2, (1.5, 1.8, 2.2, 2.5), (0, 1, 3, 4, 5, 6, 8, 10)),
    Grid("weak", "le", 0, (1,), ()),
    Grid("agreed", "ge", 1, (0,), ()),
    Grid(
        "c_r5",
        "ge",
        3,
        (2.5, 2.75, 3.25, 3.5),
        (-100, 0, 1, 1.5, 2, 4, 4.5, 5, 6, 7, 8),
    ),
    Grid(
        "c_ma20", "gt", 0, (-0.5, -0.25, 0.25, 0.5), (-100, -3, -2, -1, 1, 2, 3, 4, 5)
    ),
)
B = (
    Grid(
        "r1",
        "gt",
        5.6,
        (5.2, 5.4, 5.8, 6),
        (0, 2, 3, 3.5, 4, 4.5, 5, 6.5, 7, 7.5, 8, 8.5),
    ),
    Grid("amount", "ge", 1, (0.8, 0.9, 1.1, 1.2), (0, 0.3, 0.5, 0.7, 1.5, 2, 3, 5)),
    Grid("price", "ge", 3, (2.5, 2.8, 3.2, 3.5), (0, 1, 2, 4, 5, 6, 8, 10)),
    Grid("r1", "lt", 9.8, (9.6, 9.7, 9.9, 10), (7, 8, 8.5, 9, 9.5, 10.1, 11, 100)),
    Grid(
        "companions",
        "gt",
        0,
        (-0.2, -0.1, 0.1, 0.2),
        (-100, -1, -0.5, 0.5, 1, 1.5, 2, 3),
    ),
    Grid(
        "participation",
        "ge",
        0.5,
        (0.45, 0.475, 0.525, 0.55),
        (0, 0.2, 0.25, 0.3, 0.4, 0.6, 0.65, 0.7, 0.75, 0.8, 0.9, 1),
    ),
)
C = (
    Grid(
        "r1", "gt", 3.5, (3.1, 3.3, 3.7, 3.9), (0, 1, 2, 2.5, 3, 4, 4.5, 5, 5.6, 6, 7)
    ),
    Grid(
        "location",
        "gt",
        0.42,
        (0.37, 0.395, 0.445, 0.47),
        (-1, 0.30, 0.35, 0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 0.90),
    ),
    *B[1:],
)
LOCAL = (A, A, B, C)
DEPTH = Grid(
    "return",
    "lt",
    -8,
    (-8.5, -8.25, -7.75, -7.5),
    (-16, -14, -12, -11, -10, -9.5, -9, -7, -6.5, -6, -5, -4, -3, -2, -1, 0),
)
START = (
    Grid("ma", "gt", 0, (-0.5, -0.25, 0.25, 0.5), (-100, -2, -1, 1, 2, 3, 4)),
    Grid("old", "lt", 4, (3.5, 3.75, 4.25, 4.5), (-2, 0, 1, 2, 3, 5, 6, 7, 8, 10, 100)),
    Grid(
        "volume",
        "gt",
        1.75,
        (1.65, 1.70, 1.8, 1.85),
        (0, 1, 1.2, 1.35, 1.5, 1.6, 1.9, 2, 2.2, 2.5, 3, 4),
    ),
)


def grid_masks(x, settings):
    vals = [np.asarray(x[g.column]) for g in settings]
    clauses = [g.calc(a) for a, g in zip(vals, settings, strict=True)]
    false = np.zeros(len(vals[0]), np.int16)
    for clause in clauses:
        false += ~clause
    yield "base", 0, False, false == 0
    for a, g, ok in zip(vals, settings, clauses, strict=True):
        left = false == ~ok
        for val, near in g.range():
            yield g.column + "_" + g.comparison, val, near, left & g.calc(a, val)


@njit(cache=True)
def pick(index, day, rank, ok, n):
    top = np.full(n, -np.inf)
    chosen = np.full(n, -1, np.int32)
    for i in range(len(index)):
        t = day[i]
        if ok[i] and rank[i] > top[t]:
            chosen[t] = index[i]
            top[t] = rank[i]
    return chosen


def strength(x, branch):
    def col(key, lo, hi):
        return x[key].fillna(0).clip(lo, hi).to_numpy(np.float64)

    if branch in (0, 1):
        return {
            "r1": col("r1", -10, 10),
            "r5": 0.25 * col("r5", -15, 15),
            "location": 2 * col("location", 0, 1),
            "roles": col("strong", 0, 1) - col("weak", 0, 1),
            "companions": 0.7 * col("companions", -6, 6),
        }
    return {
        "theme_r5": col("c_r5", -12, 12),
        "theme_r20": 0.2 * col("c_r20", -30, 30),
        "r1": -0.7 * col("r1", -10, 10),
        "r5": 0.2 * col("r5", -15, 15),
        "roles": 3 * (col("strong", 0, 1) - col("weak", 0, 1)),
    }


def attach(z):
    z.population = np.array([i.bit_count() for i in range(65536)], np.uint8)
    z.depth = {}
    lines = z.menu.iloc[[5, 673, 966, 674]]
    z.span = {}
    periods = {
        w
        for row in lines.itertuples()
        for w in range(5, 21)
        if int(row.mask) & (1 << (w - 5))
    }
    for w in sorted(periods):
        terms = ft.width(z.stage, w)
        z.span[w] = terms
    for d, k in ((0, 5), (0, 673), (1, 5), (1, 673), (1, 966)):
        choice = z.menu.loc[k]
        raw = [
            (v.returns - z.points.r1.to_numpy()) if d == 0 else v.yesterday
            for w, v in z.span.items()
            if int(choice["mask"]) & (1 << (w - 5))
        ]
        i = int(choice["need"]) - 1
        depth = np.partition(np.stack(raw), i, axis=0)[i].copy()
        z.depth[d, k] = depth
    return z


def qualifies(z, d, line):
    rule = z.menu.iloc[line]
    return z.population[z.flags[d] & int(rule["mask"])] >= int(rule.need)


def conditions(z, d, line, allowed, layer, center):
    triggered = qualifies(z, d, line)
    score = z.scores[d]
    ok = z.allowed[d]
    quality = allowed & z.verdict[layer]
    n = len(z.days)
    rows = np.flatnonzero(quality & triggered).astype(np.int32)
    frame = z.points.iloc[rows]
    for key, v, local, good in grid_masks(frame, LOCAL[d]):
        out = pick(rows, z.daysnum[rows], score[rows], good, n)
        if key == "base":
            require(
                np.array_equal(ok[rows], good) and np.array_equal(out, center),
                "原选法重建不同",
            )
        else:
            yield "stock", key, v, local, out
    rows = np.flatnonzero(allowed & triggered & ok).astype(np.int32)
    for k, verdict in enumerate(z.verdict):
        if k != layer:
            yield (
                "evidence",
                "layer",
                k,
                k in (0, 1, 2, 3),
                pick(rows, z.daysnum[rows], score[rows], verdict[rows], n),
            )
    rows = np.flatnonzero(quality & ok).astype(np.int32)
    if d < 3:
        if d < 2:
            x = {"return": z.depth[d, line][rows]}
            settings = (DEPTH,)
        else:
            require(line == 5, "当前放量对照使用10日")
            x = {g.column: getattr(z.span[10], g.column)[rows] for g in START}
            settings = START
        for key, v, local, good in grid_masks(x, settings):
            if key == "base":
                require(np.array_equal(triggered[rows], good), "入场信号重建误差")
            else:
                yield (
                    "trigger",
                    key,
                    v,
                    local,
                    pick(rows, z.daysnum[rows], score[rows], good, n),
                )
    rows = rows[triggered[rows]]
    frame = z.points.iloc[rows]
    component = strength(frame, d)
    total = sum(component.values())
    require(np.array_equal(total.astype(np.float32), score[rows]), "排序权重有误")
    yes = np.ones(len(rows), bool)
    for key, term in component.items():
        for mult in (0, 0.5, 0.8, 0.9, 1.1, 1.2, 1.5, 2):
            ranking = (total + (mult - 1) * term).astype(np.float32)
            yield (
                "weight",
                key,
                mult,
                0.8 <= mult <= 1.2,
                pick(rows, z.daysnum[rows], ranking, yes, n),
            )
    for k, rank in enumerate(recipes.ranks(frame).T):
        if k != (2 if d < 2 else 0):
            yield "rank", "formula", k, False, pick(rows, z.daysnum[rows], rank, yes, n)
    yield (
        "rank",
        "reverse",
        -1,
        False,
        pick(rows, z.daysnum[rows], -score[rows], yes, n),
    )


def widths(z, d, allowed, layer):
    return ds.rb.choices(
        z, z.flags[d], z.scores[d], z.allowed[d] & allowed & z.verdict[layer], z.menu
    )


def adjacent(lines, line):
    item = lines.iloc[line]
    return (
        lines.low.sub(item.low).abs().le(1)
        & lines.high.sub(item.high).abs().le(1)
        & lines.need.sub(item.need).abs().le(1)
        & lines.skip.eq(item.skip)
    ).to_numpy()


def states(z):
    root = pt.DIR / "all"
    labels = pd.read_csv(nested.read(root, "methods.csv"))
    with np.load(nested.read(root, "masks.npz")) as raw:
        ii = np.searchsorted(raw["days"], z.days)
        require(np.array_equal(raw["days"][ii], z.days), "开关时间不符")
        masks = raw["mask"][:, ii].astype(bool)
    return labels, masks


def nearby(state, c):
    if state == 2:
        return c.family == "advance" and abs(c.level - 50) <= 5
    if state == 18:
        return (
            c.family == "band"
            and abs(c.level - 54) <= 2
            and abs(c.other - 5) <= 2
            and c.period == 1
        )
    return state == 1 and c.family == "index" and c.period == 20 and abs(c.level) <= 1


def cap_choices(k):
    for i in range(len(recipes.GAPS)):
        if i != k:
            yield i, abs(k - i) == 1


def market_options(z):
    for i, r in z.names.iterrows():
        if (
            i == 33
            or r.study == "base"
            or (r.study == "grid" and r.hot == 50 and r.limit == 80)
        ):
            continue
        near = r.study == "grid" and abs(r.hot - 50) <= 2 and abs(r.limit - 80) <= 2
        yield i, near

"""把不同搜索的收盘买点和切换条件放回相同风险底稿，冻结每一笔入场所选卖法。"""

from dataclasses import dataclass
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import (
    full_tape as ft,
    line_index as li,
    line_menu as lm,
    nested,
    pair_panel as pp,
    pair_thresholds as pt,
    reversal_base as rb,
    reversal_cross as rc,
    reversal_rank as rr,
    tape_check as tc,
    universal_links as ul,
)
from ..settings import require

DIR = ft.DIR / "decisions"
PAIR = (0, 1, 5, 6, 7, 8, 12, 13, 27, 28, 29, 30, 37, 38, 39)
MIX = (
    0,
    3,
    6,
    54,
    57,
    63,
    66,
    69,
    117,
    120,
    123,
    126,
    169,
    217,
    243,
    286,
    301,
    323,
    377,
    418,
    473,
    539,
)
LINES = {
    "L10": (5, 33, 0, 183),
    "L3": (673, 33, 0, 183),
    "L4": (674, 119, 0, 183),
    "L5": (26, 119, 0, 205),
    "L8": (678, 33, 0, 183),
    "L21": (1019, 66, 3, 207),
    "L24": (68, 232, 4, 140),
    "L23": (455, 21, 2, 155),
}
WATCH = (
    "L10",
    "L3",
    "L4",
    "L5",
    "P6",
    "P27",
    "X0",
    "X3",
    "X54",
    "X63",
    "X66",
    "X117",
    "X120",
    "X473",
)
DUAL = ("X3", "X66", "X120", "X0", "X117", "X473")
RESET = 18


@dataclass(frozen=True)
class Side:
    # branch=-1 表示原 576 条技术组合中的规则
    expert: int
    branch: int
    line: int
    market: int
    cap: int
    sell: int


def expert(book, i):
    r = book.iloc[i]
    return Side(i, -1, -1, int(r.market), int(r.cap), int(r.sell))


def window(d, i):
    return Side(rb.EXPERTS[d], d, i, 33, rb.CAPS[d], rb.SALES[d])


def define(book):
    ids = pd.read_csv(nested.read(pp.DIR, "ids.csv")).set_index("id")
    rules = pd.read_csv(nested.read(rr.DIR, "ids.csv")).set_index("id")
    sides = []
    entries = []

    def put(name, state, y, n):
        for item in (y, n):
            if item not in sides:
                sides.append(item)
        entries.append(
            dict(algo=name, state=state, yes=sides.index(y), no=sides.index(n))
        )

    for label, (i, g, c, s) in LINES.items():
        leg = Side(14, 3, i, g, c, s)
        put(label, 0, leg, leg)
    for i in PAIR:
        v = ids.loc[i]
        put(f"P{i}", int(v.state), expert(book, int(v.yes)), expert(book, int(v.no)))
    for i in MIX:
        row = rules.loc[i]
        gate, branch = rc.GATES[int(row.gate)]
        put(
            f"X{i}",
            gate if gate >= 0 else RESET,
            window(int(row.definition), int(row.yes)),
            window(branch, int(row.no)),
        )
    for i in (259, 62, 86, 192):
        s = expert(book, i)
        put(f"S{i}", 0, s, s)
    v = pd.DataFrame(entries)
    require(set(WATCH) <= set(v.algo) and v.algo.is_unique, "缺少主要规则")
    return v, sides


def masks(stage, dates):
    path = pt.DIR / "all"
    frame = pd.read_csv(nested.read(path, "methods.csv"))
    top = frame[frame.family == "original"].sort_values("level")
    added = frame[
        (frame.family == "band")
        & (frame.level == 54)
        & (frame.other == 5)
        & (frame.period == 1)
    ]
    require(len(top) == 18 and len(added) == 1, "开关索引变化")
    with np.load(nested.read(path, "masks.npz")) as data:
        idx = np.searchsorted(data["days"], dates)
        require(np.array_equal(data["days"][idx], dates), "切换覆盖不足")
        table = data["mask"][np.r_[top.path.to_numpy(), added.path.to_numpy()]][:, idx]
    return table


def state(stage):
    z = ft.load(stage)
    book = pd.read_csv(
        ft.rl.guarded.DIR
        / "switch"
        / ("early_menu" if stage == "past" else "technical")
        / "experts.csv"
    )
    z.menu = lm.windows()
    z.methods, z.sides = define(book)
    z.switches = masks(stage, z.days)
    z.names, z.gates = li.markets(z.frame)
    z.book = book
    require(
        np.array_equal(z.switches[2], z.frame.advance >= 0.5)
        and np.array_equal(z.market, z.gates[:37]),
        "收盘市场条件有误",
    )
    with np.load(nested.read(rb.DIR / stage, "eligibility.npz")) as f:
        z.flags, z.allowed, z.scores = f["features"], f["eligible"], f["score"]
    z.index = pd.DataFrame([vars(s) for s in z.sides]).rename_axis("side").reset_index()
    z.values = tc.original(z.points)
    z.daysnum = z.points.intra.to_numpy(np.int32)
    z.offset = np.searchsorted(z.daysnum, np.arange(len(z.days) + 1))
    z.axis = ul.axes(book)
    z.method_id = z.methods.set_index("algo")
    return z


def available(z, risk):
    return z.points["regular" + str(risk)].to_numpy(), z.regular[risk - 1]


def evidence(z, scenario):
    from . import announced_replay as ar

    root = ar.DIR / str(scenario) / z.stage
    with np.load(nested.read(root, "masks.npz"), allow_pickle=False) as f:
        t = z.points.t.to_numpy(int)
        j = z.points.j.to_numpy(int)
        dt = np.minimum(t + 1, len(f["days"]) - 1)
        require(
            np.array_equal(f["codes"], z.codes)
            and np.array_equal(f["days"][t], z.days[z.daysnum]),
            "公告和行情日期错位",
        )
        return ~f["close"][t, j], ~f["pre"][dt, j] & (z.event >= 0)


def select(z, allowed, sides=None, more=None):
    if sides is None:
        sides = z.sides
    rows = np.full((len(sides), len(z.days)), -1, np.int32)
    experts = [k for k, a in enumerate(sides) if a.branch < 0]
    if experts:
        sequence = [sides[k].expert for k in experts]
        axes = z.axis[sequence].copy()
        axes[:, 4] = 0
        require(z.market[0].all(), "初筛要求覆盖全部市场")
        rows[experts] = tc.choose(
            z.daysnum, z.offset, *z.values, axes, z.market, allowed
        )
    for d in range(4):
        group = [k for k, a in enumerate(sides) if a.branch == d]
        if not group:
            continue
        candidates = z.allowed[d] & allowed
        flags = z.flags[d]
        values = z.scores[d]
        if more is not None:
            candidates, flags, values = more(z, d, candidates, flags, values)
        subset = z.menu.iloc[[sides[k].line for k in group]]
        rows[group] = rb.choices(z, flags, values, candidates, subset)
    return rows


def prepare(z, selected, accepted, sides=None, market=None):
    if sides is None:
        sides = z.sides
    active = z.gates if market is None else market
    ids = np.where(active[[r.market for r in sides]], selected, -1)
    caps = np.array([r.cap for r in sides])
    exits = np.array([r.sell for r in sides])
    p, s = tc.fills(z, ids, accepted, caps, exits)
    return SimpleNamespace(
        ids=ids, p=p, s=s, prices=(p, s, z.opening, z.mark), sides=sides
    )


def routes(z, subset=None, switches=None):
    matrix = z.switches if switches is None else switches
    table = z.methods if subset is None else z.method_id.loc[list(subset)]
    return np.where(
        matrix[table.state.to_numpy()],
        table.yes.to_numpy()[:, None],
        table.no.to_numpy()[:, None],
    ).astype(np.int32)

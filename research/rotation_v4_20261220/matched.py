"""在同一选股、持有期限、买卖和资金背景下做差。速度只来自并行账户，不提前跳过已知结局的机会。"""

from __future__ import annotations

from hashlib import sha256
from itertools import product
from time import monotonic

import numpy as np
import pandas as pd

from . import batch, grid, guard, local
from . import engine as e
from . import extension as ex
from . import rules as r
from .inputs import FIRST, check

# 动作对应快侧，慢侧均沿用上一轮 J。except 为比较方便在观测质量时保留独立信号。
ACTIONS = {
    "fixed": ("base", 0, 0),
    "extend": ("extend", 0, 0),
    "serial": ("serial", 0, 0),
    "serial_part": ("serial_part", 0, 0),
    "half": ("half", 1, 50),
    "both": ("both", 1, 100),
    "large": ("half", 1, 100),
    "light": ("both", 1, 50),
    "alone": ("both", 2, 100),
    "small": ("half", 2, 50),
    "regardless": ("both", 0, 100),
    "passive": ("idle", 1, 100),
}
GROUPS = ("allocation", "threshold", "price", "timing", "market")
METHODS = [
    r.Funds(),
    r.KK,
    ex.G10,
    ex.FUNDS[4],
    ex.FUNDS[6],
    ex.G15,
    ex.F10,
    r.Funds(8, 35, 65, 10),
    r.Funds(8, 15, 85, 10),
]


def h(kind="both", base="KK4", money=2, cap=100, price=50, protect=200, **changes):
    act, gate, budget = ACTIONS[kind]
    p = guard.model(base, act, 0)
    f, s = local.parts(p)
    m = METHODS[money]
    if base == "GK4":
        m = m._replace(a=100 - m.a, b=100 - m.b)
    # 被动对照仅加买，不带有动态续持。
    f = f._replace(
        feasible=gate,
        cap=cap,
        bid_adj=price,
        protect=protect,
        liquidate=1,
        cool=1,
        parallel=budget,
    )
    g = {k[2:]: v for k, v in changes.items() if k.startswith("s_")}
    a = {k: v for k, v in changes.items() if not k.startswith("s_")}
    return local.pair(f._replace(**a), s._replace(**g), m)


def named():
    return {
        "H10": h(),
        "H75": h("half", cap=75, price=0),
        "H0": h("extend"),
        "H5": h(money=0),
        "H20": h(money=3),
        "H4": h(money=1),
        "H25": h(cap=75, price=0),
        "H50": h("half"),
        "H100": h(price=0),
        "Hsmall": h("small", cap=75, price=0),
        "Halone": h("alone"),
        "H_serial": h("serial"),
        "H_part": h("serial_part"),
        "H_large": h("large"),
        "H_unchecked": h("regardless"),
        "H_due": h(style=9),
        "H_no_guard": h(protect=0),
        "H_no_renew": h(extra=0),
        "H_no_mkt": h(market=0),
        "H_no_q": h(quality=0),
        "H_no_hold": h(hold=0),
        "H_no_dynamic": h("fixed", protect=0),
        "H_solo_price": h("extend", protect=0),
        "H_G": h(base="GK4"),
        "H_Gpart": h("half", base="GK4", cap=75, price=0),
        "P20": guard.recover("KK4", "protection", 53776),
        "B100": guard.recover("KK4", "budget", 44693),
        "B4": guard.recover("KK4", "budget", 134119),
        "P10": guard.recover("KK4", "combined", 91263),
        "C75": guard.recover("KK4", "combined", 93201),
        "L62": guard.recover("KK4", "combined", 255594),
        "S20": h("half", money=3, price=0, cap=625),
    }


def axes(group):
    if group == "allocation":
        return dict(
            kind=tuple(ACTIONS),
            money=range(len(METHODS)),
            cap=(625, 75, 85, 100),
            price=(0, 25, 50),
            protect=(0, 150, 200, 250),
            life=(3, 4, 5),
            s_life=(6, 7, 8),
        )
    if group == "threshold":
        return dict(
            kind=("extend", "serial", "half", "both", "large", "alone"),
            money=(2, 3),
            cap=(75, 100),
            protect=(0, 200),
            quality=(1, 3, 5, 7),
            hold=(3, 4, 5, 7),
            start=(1, 2, 3),
            hurdle=(-20, 0, 20),
            edge=(20, 40, 60),
            strong=(0, 15, 30),
        )
    if group == "price":
        return dict(
            kind=("extend", "serial", "half", "both", "alone"),
            money=(0, 1, 2, 3),
            cap=(75, 100),
            price=(0, 25, 50, 75, 100),
            protect=(0, 200),
            lead=(40, 50, 60),
            s_lead=(50, 60, 70),
            br=(0, 10, 20, 30),
            s_br=(0, 10, 20),
            ask=(0, 1, 2),
        )
    if group == "timing":
        return dict(
            kind=("fixed", "extend", "serial", "half", "both", "alone"),
            money=(0, 1, 2, 3),
            cap=(75, 100),
            protect=(0, 200),
            life=(2, 3, 4, 5, 6),
            extra=(0, 1, 2, 3, 4, 5),
            life_b=(2, 3, 4),
            s_life=(5, 6, 7, 8),
            s_life_b=(3, 4, 5),
            trail=(1, 2, 3),
            s_trail=(2, 3),
        )
    if group == "market":
        return dict(
            kind=("extend", "serial_part", "half", "both", "alone"),
            money=(1, 2, 3),
            cap=(75, 100),
            market=(0, 1, 2, 3, 4, 5, 6),
            surround=(-25, -10, 0, 10, 25),
            strong=(0, 15, 25, 50),
            protect=(0, 150, 200, 250, 300),
            cool=(0, 1),
            setback=(0, 50, 100),
        )
    raise KeyError(group)


def params(group, idx):
    a = axes(group)
    indexes = np.unravel_index(idx, tuple(map(len, a.values())))
    return {k: v[j] for j, (k, v) in zip(indexes, a.items(), strict=True)}


def configuration(base, d):
    if "ask" in d:
        x, y = ((0, 0), (40, 25), (50, 50))[d.pop("ask")]
        d.update(lift=x, s_lift=y, wait=2 if x else 0, s_wait=2 if y else 0)
    return h(base=base, **d)


def recover(base, group, idx):
    return configuration(base, params(group, idx))


def setup(base, group):
    a = axes(group)
    left = {}
    right = {}
    w = {}
    jobs = np.empty((int(np.prod(list(map(len, a.values())))), 3), np.int32)
    for j, vals in enumerate(product(*a.values())):
        p = configuration(base, dict(zip(a, vals, strict=True)))
        jobs[j] = (
            left.setdefault(p.left, len(left)),
            right.setdefault(p.right, len(right)),
            w.setdefault(p.funds, len(w)),
        )
    jobs[:, 1] += len(left)
    return (
        np.array(list(left) + list(right), np.int32),
        np.array(list(w), np.int32),
        jobs,
    )


def effects(x, y, names):
    a = x.reshape(-1, x.shape[-1])
    b = y.reshape(-1, y.shape[-1])
    dif = a - b
    values = {"n": len(a)}
    for j, k in enumerate(names):
        direction = -1 if k in ("dd", "stress_dd") else 1
        z = direction * dif[:, j]
        values[k + "_up"] = (z > 1e-10).sum()
        values[k + "_down"] = (z < -1e-10).sum()
        values[k + "_med"] = np.median(dif[:, j])
        values[k + "_avg"] = np.mean(dif[:, j])
    return values


def experiment(data, base, group):
    args = setup(base, group)
    axes0 = axes(group)
    best, ok, raw, scenes, x = grid.robust(data, FIRST, args, base, details=True)
    head = {"base": base, "group": group}
    low = np.min([a[:, 0] for a in x], axis=0)
    maximum = np.max([a[:, 1] for a in x], axis=0)
    names = ("gain", "dd", "win", "sharpe", "stress", "stress_dd", "score")
    arr = np.column_stack([best[:, [0, 1, 2, 4]], x[-1][:, [0, 1]], raw]).reshape(
        *map(len, axes0.values()), -1
    )
    effect = []
    profile = []
    peaks = []
    lookup = np.arange(len(best)).reshape(arr.shape[:-1])

    def compare(name, left, right):
        effect.append(dict(**head, change=name, **effects(left, right, names)))

    for key, levels in axes0.items():
        view = np.moveaxis(arr, list(axes0).index(key), 0)
        for j, item in enumerate(levels):
            z = view[j].reshape(-1, len(names))
            profile.append(
                dict(
                    **head,
                    field=key,
                    value=item,
                    n=len(z),
                    **dict(zip(names, np.median(z, axis=0), strict=True)),
                )
            )
            if j and key in (
                "protect",
                "price",
                "cool",
                "cap",
                "extra",
                "ask",
                "setback",
            ):
                compare(key + "_" + str(item) + "-" + str(levels[0]), view[j], view[0])
    kinds = axes0["kind"]
    for x1, y1 in (
        ("extend", "fixed"),
        ("half", "extend"),
        ("both", "extend"),
        ("serial", "extend"),
        ("serial_part", "extend"),
        ("half", "serial_part"),
        ("both", "serial"),
        ("both", "half"),
        ("alone", "both"),
        ("large", "both"),
        ("light", "half"),
        ("small", "half"),
        ("both", "regardless"),
        ("serial_part", "serial"),
        ("passive", "fixed"),
        ("both", "passive"),
    ):
        if x1 in kinds and y1 in kinds:
            compare(x1 + "-" + y1, arr[kinds.index(x1)], arr[kinds.index(y1)])
    ref = batch.frame(data, r.OLD)
    summary = []
    for k, index in list(zip(kinds, lookup, strict=True)) + [("any", lookup)]:
        a = index.ravel()
        selected = a[ok[a]]
        for choose in (False, True):
            q = selected
            if choose:
                q = q[
                    grid.okclean(best[q])
                    & (best[q, 14] >= 3)
                    & (best[q, 15] >= 2)
                    & (best[q, 16] >= 2)
                ]
            if not len(q):
                continue
            desc = dict(**head, kind=k, filtered=choose)
            summary.append(
                dict(
                    **desc,
                    n=len(q),
                    med=np.median(best[q, 0]),
                    maximum=np.max(best[q, 0]),
                    min_dd=np.min(best[q, 1]),
                    sr=np.max(best[q, 4]),
                    **{
                        "beat_" + tag: grid.beat(best[q], v.to_numpy()).sum()
                        for tag, v in ref.iterrows()
                    },
                )
            )
            for how, score in (
                ("score", raw),
                ("sharpe", best[:, 4]),
                ("gain", best[:, 0]),
                ("floor", low),
                ("stress", scenes[-1]),
            ):
                idx = q[np.argmax(score[q])]
                peaks.append(
                    dict(
                        **desc,
                        how=how,
                        idx=idx,
                        raw=raw[idx],
                        floor=low[idx],
                        worst_dd=maximum[idx],
                        **dict(zip(e.FIELDS, best[idx], strict=True)),
                    )
                )
    digest = sha256(
        np.round(np.column_stack([best, raw, scenes.T]), 10).astype("<f8").tobytes()
    ).hexdigest()
    return (
        peaks,
        summary,
        profile,
        effect,
        [dict(**head, positions=len(best), eligible=ok.sum(), digest=digest)],
    )


def run(data):
    check()
    tables = {"peaks": [], "summary": [], "axes": [], "effects": [], "size": []}
    start = monotonic()
    for group, base in product(GROUPS, grid.BASES):
        values = experiment(data, base, group)
        for name, z in zip(tables, values, strict=True):
            tables[name].extend(z)
        print(
            base,
            group,
            values[-1][0]["positions"],
            round(monotonic() - start, 1),
            flush=True,
        )
    return {k: pd.DataFrame(v) for k, v in tables.items()}

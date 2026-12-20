"""在原 S 高板条件下压低 W 和 K 新单。单侧减半只一次，持仓和历史不变。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
from itertools import product

import numpy as np
import pandas as pd

from research.regime_v4_20261219 import inputs

from . import basis as b
from . import surface as su
from . import wider

PIN = "ad5bdb8bc3fb2eb1aa3915c0d8b11773dc973d1f80ae77ff47a7a204bc528999"
TERMS = ("W", "K", "G")
SOURCE = ("W", "K", "K15", "K15W", "K30W")
NAMES = ("W", "K", "K15", "G", "S", "HW", "HK", "HK15")
LABELS = tuple(product(NAMES, TERMS, (5, 6, 7)))
PICKS = (
    "funded",
    "stable",
    "KG",
    "opposed",
    "same",
    "three",
    "score",
    "gain",
    "sharpe",
)
CASES = (*b.MODES, "late")


def flags(a, early=False):
    m = inputs.load(early).frame
    np.testing.assert_array_equal(m.day, a.tape.day)
    masks = {}
    for k, col in (("H", "board"), ("M", "m_height")):
        z = m[col].rolling(5).sum()
        for v in (50, 55, 60, 65, 70):
            masks[k + str(v)] = (z >= v).to_numpy()
        ref = z.shift().rolling(240, min_periods=160).quantile(0.90)
        masks[k + "rank"] = (z >= ref).to_numpy()
        for ix in np.flatnonzero(a.tape.code >= 0):
            before = z.iloc[max(0, ix - 240) : ix].dropna().to_numpy()
            expected = len(before) >= 160 and z.iloc[ix] >= np.quantile(before, 0.9)
            assert expected == masks[k + "rank"][ix]
    np.testing.assert_array_equal(a.meta.S_cut, masks["H60"])
    return masks


def reduce(a, q, mask):
    t = a.tape
    add = []
    names = dict(q)
    mapping = {}
    for tag in SOURCE:
        r = q[tag]
        assert r.gate == 1
        if r.weight not in mapping:
            col = t.budget[:, r.weight, :].copy()
            # 对读出的原乘数做一次减半，精度仍以 25% 的计价档为准。
            col[:, mask] = np.rint(col[:, mask] * 0.5 * 2500) / 2500
            mapping[r.weight] = t.budget.shape[1] + len(add)
            add.append(col)
        names["H" + tag] = r._replace(weight=mapping[r.weight])
    return replace(
        a,
        tape=t._replace(
            budget=np.concatenate((t.budget, np.stack(add, axis=1)), axis=1)
        ),
    ), names


def states(names):
    rules = [
        b.change(names[k], b.shape(names[s]._replace(life_l=age)))
        for k, s, age in LABELS
    ]
    assert len(rules) == len(set(rules))
    return rules


def simple(q):
    return {
        "H_G50": b.Pair(q["G"], q["HK"]),
        "H_G30": b.Pair(q["G"], q["HK"], 0.30),
        "H_G40": b.Pair(q["G"], q["HK"], 0.40),
        "H_WK": b.Pair(q["HW"], q["HK"]),
        "H_Kpair": b.Pair(q["HK"], q["HK15W"]),
        "H_WG": b.Pair(q["HW"], q["G"]),
        "H_GW30": b.Pair(q["G"], q["HK15W"], 0.30),
        "H_GW50": b.Pair(q["G"], q["HK15W"]),
        "H_mix": b.Pair(q["G"], q["HK30W"], 0.30),
        "H_WKs": b.Pair(q["HK"], q["HK15W"], 0.3),
    }


def search(a, q):
    assert (
        sha256(
            (b.HERE / "DEFENSE_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    rules = states(q)
    t, book = b.block(a, rules)
    source = np.array([r[0].removeprefix("H") for r in LABELS])
    guards = np.array([r[0].startswith("H") for r in LABELS])
    active = np.array([r.gate for r in rules])
    mixed = active[:, None] != active
    kg = ((source == "K")[:, None] & (source == "G")) | (
        (source == "G")[:, None] & (source == "K")
    )
    logs = []
    selected = []
    for window in (*b.EFFECTIVE, "reg", "long", "recent"):
        v, s = b.train(t, window)
        x, near, different, best, signs = wider.pair_grid(
            v, book, s, rules.index(q["W"]), wider.SHARES, CASES
        )
        y, three, _, _, _ = wider.pair_grid(
            v, book, s, rules.index(q["W"]), wider.SHARES, b.MODES
        )
        logs.append(
            dict(
                window=window,
                first=v.day[s],
                last=v.day[-1],
                rules=len(rules),
                positions=len(rules) * (len(rules) - 1) // 2 * 19,
                eligible=int((near > -1e4).sum()),
                diverse=int(np.triu(different, 1).sum()),
                **signs,
            )
        )
        if window == "reg":
            store = x.copy()
            main = different
        if window in ("long", "recent"):
            np.minimum(store, x, out=store)

        def emit(name, k, raw, z, dis, scope):
            if k is None:
                return
            i, j, part = k
            selected.append(
                dict(
                    window=scope,
                    kind=name,
                    left=i,
                    right=j,
                    share=wider.SHARES[part],
                    anchor=raw[k],
                    neighbor=z[k],
                    distinct=dis[i, j],
                    defense=bool(guards[i] or guards[j]),
                    **{
                        u + key: val
                        for n, u in ((i, "left_"), (j, "right_"))
                        for key, val in zip(
                            ("template", "quote", "term"), LABELS[n], strict=True
                        )
                    },
                )
            )

        def picks(scope, values, score, diff):
            for name, mask in (
                ("stable", np.ones_like(diff)),
                ("funded", diff),
                ("KG", kg),
                ("opposed", mixed & diff),
                ("same", ~mixed),
                ("cut_only", mixed & diff & (guards[:, None] | guards)),
            ):
                k = su.top(score[:, :, 4:-4], mask)
                emit(
                    name, (*k[:2], k[2] + 4) if k else None, values, score, diff, scope
                )
            emit("score", su.top(score), values, score, diff, scope)

        picks(window, x, near, different)
        emit("three", su.top(three), y, three, different, window)
        for c, name in ((1, "gain"), (3, "sharpe")):
            emit(
                name,
                tuple(map(int, best[best[:, c, 0].argmax(), c, 1:])),
                x,
                near,
                different,
                window,
            )
        if window == "recent":
            picks(
                "minimum",
                store,
                su.smooth(store, np.empty((len(book), 0), np.int32)),
                main,
            )
    return pd.DataFrame(selected), pd.DataFrame(logs)


def options(names, frame):
    policies = simple(names)
    r = states(names)
    chosen = {
        (v.window, v.kind): b.Pair(r[v.left], r[v.right], float(v.share))
        for v in frame.itertuples()
    }
    for (w, k), p in chosen.items():
        if w in ("reg", "minimum"):
            policies["H_" + w + "_" + k] = p
        if w == "early" and all((u, k) in chosen for u in b.EFFECTIVE):
            policies["H_roll_" + k] = b.rolling({s: chosen[s, k] for s in b.EFFECTIVE})
            policies["H_fixed_" + k] = p
    return policies

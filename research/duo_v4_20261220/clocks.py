"""从特征时点、账户前缀及独立日账三个层次交叉验算。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import audit, engine, metrics, timing
from research.multi_v4_20261220.rules import SCENES
from research.regime_v4_20261219 import inputs

from . import basis as b
from . import catalog as cat
from . import kernel as h
from . import portfolio as po
from . import sizing, suite, surface, wider


def factors(a, f):
    """另从当日首名的成交额、开盘和当日参考价手算过去首名分位。"""
    src = inputs.load(False)
    t = a.tape
    values = []
    history = {"amount": [], "gapmin40": []}
    for i in np.flatnonzero(t.code >= 0):
        pos = src.ids[i, t.leg[i]]
        name = src.stocks[pos]
        assert name == a.names[t.code[i]]
        z = t.bars[max(0, i - 39) : i + 1, t.code[i]]
        gap = (
            np.min(z[:, 1] / z[:, 0] - 1)
            if i >= 40 and (z[:, :5] > 0).all()
            else np.nan
        )
        row = dict(day=t.day[i], symbol=name)
        for k, v in (("amount", src.features[pos, 7]), ("gapmin40", gap)):
            valid = np.isfinite(v)
            y = history[k][-60:]
            r = (
                sum(int(v > q) - int(v < q) for q in y) / len(y)
                if valid and len(y) >= 20
                else 0.0
            )
            assert f.iloc[i][k] == r
            row.update({k: v, k + "_n": len(y), k + "_rank": r})
            if valid:
                history[k].append(float(v))
        values.append(row)
    return pd.DataFrame(values)


def array(t, p, start, idx):
    lo = t.day.searchsorted(start)
    stop = len(t.day)
    empty = np.zeros((stop, 2), np.int32)
    x, y, _ = po.independent(t, *po.clocks(t, p), lo, stop, idx, empty, empty)
    target = po.adjust(x, y, po.mandate(t.day[lo:], p), *po.param(p))
    return po.assemble(x, y, target, p.reset)[0]


def prefixes(a, opts):
    out = []
    named = [k for k in cat.PROBES if k in opts]
    remap = {
        k + side: r
        for k in named
        for side, r in (("L", opts[k].left), ("R", opts[k].right))
    }
    t, rules = timing.slice_rules(a, remap)
    for tag in named:
        p = replace(opts[tag], left=rules[tag + "L"], right=rules[tag + "R"])
        start = b.G if cat.moving(tag, opts) else b.MAIN
        lo = t.day.searchsorted(start)
        for mode in ("matched", "joint"):
            v = SCENES.index(mode)
            expected = array(t, p, start, v)
            n = 0
            for last in range(lo + 1, len(t.day) + 1):
                z = array(timing.short(t, last), p, start, v)
                if not np.array_equal(z, expected[: len(z)]):
                    raise AssertionError((tag, mode, t.day[last - 1]))
                n += len(z)
            out.append(
                dict(
                    tag=tag,
                    origin=start,
                    mode=mode,
                    dates=len(expected),
                    rows=n,
                    fields=len(po.DAYS),
                    max_diff=0.0,
                )
            )
    return pd.DataFrame(out)


def mark(g):
    v = metrics.measure(g)
    logg = np.log(g.nav / g.nav.shift(fill_value=1.0))
    two = logg.groupby(logg.index // 100).sum().clip(lower=0.0).nlargest(2).sum()
    r = logg.sum() * 242 / len(g)
    y = (logg.sum() - two) * 242 / len(g)
    x = g.nav / g.nav.shift(fill_value=1.0) - 1
    score = (
        0.5 * v["sharpe"]
        + 0.15 * x.mean() * 242 / (v["downside"] + 0.04)
        + 0.2 * y / (v["vol"] + 0.03)
        + 0.15 * r / (v["dd"] + 0.05)
        + 0.30 * r
        + 1.50 * ((v["w"] + 5) / (v["n"] + 10) - 0.5)
        - v["dd"]
    )
    return np.asarray(
        [
            score,
            v["gain"],
            v["dd"],
            v["win"],
            v["n"],
            v["sharpe"],
            v["vol"],
            r,
            y,
            v["downside"],
            v["multi"],
            v["w"],
        ]
    )


def pairs(a, q):
    """逐日非压缩日账与搜索内核比，相邻报价、极值、截断和未平仓均抽验。"""
    choices = suite.table("picks")
    rs = b.design(q)
    t, book = b.block(a, rs)
    rng = np.random.default_rng(202612201)
    logs = []
    for window in b.WINDOWS:
        x, lo = b.train(t, window)
        count = len(x.day) - lo
        for mode in b.MODES:
            raw, ids, ym = h.pool(x, book, lo, mode)
            tests = [
                (z.left, z.right, z.part, z.kind)
                for z in choices[choices.window == window].itertuples()
            ]
            tests.extend(
                (int(i), int(j), int(k), "random")
                for i, j, k in rng.integers(
                    [0, 0, 0], [len(rs), len(rs), 9], size=(32, 3)
                )
            )
            for i, j, k, label in tests:
                path = h.summary(raw[ids[i]], raw[ids[j]], ym, count, b.SHARES)
                expect = path[k, [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 13, 14]]
                p = b.Pair(rs[i], rs[j], float(b.SHARES[k]))
                g, _, _ = po.view(
                    a.tape, p, b.WINDOWS[window][0], mode, b.WINDOWS[window][1]
                )
                actual = mark(g)
                np.testing.assert_allclose(expect, actual, atol=1e-10, rtol=1e-10)
                logs.append(
                    dict(
                        window=window,
                        mode=mode,
                        kind=label,
                        left=i,
                        right=j,
                        part=k,
                        held=g.held.iloc[-1],
                        score=actual[0],
                        max_diff=np.max(np.abs(actual - expect)),
                    )
                )
    return pd.DataFrame(logs)


def grids(a, f, q):
    choices = suite.table("picks")
    full = b.design(q)
    others = [b.change(q[k], terms) for k in b.FRONT for terms in wider.TERMS]
    log = []
    for name in b.EFFECTIVE:
        rs, _, _ = sizing.new_rules(q, f, choices, name)
        for label, book in (("core", full), ("sizing", rs), ("wide", others)):
            t, z = b.block(a, book)
            x, j = b.train(t, name)
            for m in b.MODES:
                c = np.arange(len(engine.FIELDS))
                mode = SCENES.index(m)
                v = engine.grid(x, z, j, len(x.day), mode, c)
                y = engine.grid(t, z, j, len(x.day), mode, c)
                np.testing.assert_array_equal(y, v)
                if label == "wide":
                    saved = suite.table("wide_log")
                    assert saved.loc[
                        (saved.window == name) & (saved["mode"] == m), "sha256"
                    ].item() == surface.fingerprint(v)
                log.append(
                    dict(
                        window=name,
                        grid=label,
                        mode=m,
                        start=x.day[j],
                        end=x.day[-1],
                        until=b.WINDOWS[name][1],
                        rules=len(book),
                        fields=len(c),
                        difference=0.0,
                        hash=surface.fingerprint(v),
                    )
                )
    return pd.DataFrame(log)


def replay(a, f, q, opts):
    rng = np.random.default_rng(202612202)
    samples = []
    for family, values in (
        ("standard", b.design(q)),
        ("wide", [b.change(q[k], z) for k, z in product(b.FRONT, wider.TERMS)]),
        ("size", sizing.new_rules(q, f, suite.table("picks"), "reg")[0]),
    ):
        for j, i in enumerate(rng.choice(len(values), 48, replace=False)):
            samples.append((family, str(i), values[i], SCENES[j % len(SCENES)]))
    for tag in cat.CORE:
        samples.extend(
            ("actual", tag, r, scene)
            for scene in ("direct", "five", "joint", "late")
            for r in cat.parts(tag, q, opts)
        )
    output = []
    for family, k, r, mode in samples:
        g, d, error = audit.verify(a, r, b.G, mode)
        output.append(
            dict(
                grid=family,
                tag=k,
                mode=mode,
                error=error,
                n=len(d["trades"]),
                days=len(g),
                carry=g.held.iloc[-1],
                deferrals=g.delayed.sum(),
            )
        )
    return pd.DataFrame(output)


def sentinel():
    # 不够笔数的位置，即便在全部口径都未入围，也不能被初始正值保留。
    ids = np.arange(4)
    sums = np.zeros((4, 4, 9))
    worst = np.full_like(sums, 1e6)
    for j in range(3):
        ok = np.ones((4, 4), bool)
        ok[j, 3] = False
        ok[0, 1] = False
        surface.update(sums, worst, ok, np.ones((4, 4, 9, 5)), ids, 1.0)
    z = sums * 0.4 / 3 + worst * 0.6
    near = surface.smooth(z, np.empty((4, 0), np.int32))
    assert (near[0, 1] < -1e4).all() and (near[:3, 3] < -1e4).all()
    assert np.all(near[:2, 2] == 0)
    assert surface.top(near) == (0, 2, 0)


def run(a, f, q, opts):
    from research.d2w_v4_20261220.designs import Lab
    from research.regime_v4_20261219 import panel

    sentinel()
    output = timing.features(a, f)
    output["factor_evidence"] = factors(a, f)
    p = panel.restore(False)
    test = timing.original(p, Lab.from_panel(p))
    output.update({"clock_" + k: v for k, v in test.items()})
    del p
    print("逐日前缀与批量评分核对。", flush=True)
    output["prefix"] = prefixes(a, opts)
    output["grid_ledger"] = pairs(a, q)
    print("物理截断训练样本，额外抽查成交表。", flush=True)
    output["grid_truncate"] = grids(a, f, q)
    output["comparison"] = replay(a, f, q, opts)
    return output

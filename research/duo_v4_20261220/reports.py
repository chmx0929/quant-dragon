"""复核旧证据、逐年估值、启动时点与上游一致性。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import blend, checks, engine, metrics
from research.multi_v4_20261220.rules import SCENES

from . import basis as b
from . import catalog as cat
from . import portfolio as po
from . import separate, traces

EARLY = 20110101
START = 20170101
DAILY = "nav cash gross dd bought used release held sold won delayed orders added reserved".split()


def original(a, q, start, mode, shock=None):
    x, y, c = blend.align(a, q, "S2", "K", start, mode, shock)
    g, lot, w = blend.combine(x, y, 0.5, True)
    g["reserved"] = (
        sum(
            v.path.nav * v.path.fraction * np.r_[s[1:], s[-1]]
            for v, s in zip((x, y), w, strict=True)
        )
        / g.nav
    )
    assert np.all(g.reserved * g.nav <= g.cash + 1e-10)
    assert np.all(g.used <= (g.reserved * g.nav).shift(fill_value=0) + 1e-10)
    return g, dict(
        conflicts=c, shared=int((lot.pieces > 1).sum()), max_reserved=g.reserved.max()
    )


def view(a, q, opts, tag, start=b.G, mode="matched", shock=None):
    if tag == "Original":
        return original(a, q, start, mode, shock)
    if tag in q:
        g, m = engine.sim(a.tape, q[tag], start, mode, shock=shock)
        g["reserved"] = g.fraction
        assert np.all(g.used <= g.cash.shift(fill_value=1.0) + 1e-10)
        return g, dict(conflicts=0, shared=0, max_reserved=g.reserved.max())
    g, res, c = po.view(
        a.tape,
        opts[tag],
        start,
        mode,
        shocks=(shock, shock) if shock is not None else None,
    )
    return g, dict(conflicts=c, **po.overlap(g))


def compare(x, y, keys, fields):
    assert (
        len(x) == len(y) > 0
        and not x.duplicated(keys).any()
        and not y.duplicated(keys).any()
    )
    dx = x.set_index(keys).sort_index()
    dy = y.set_index(keys).sort_index()
    assert dx.index.equals(dy.index)
    a = dx[fields].to_numpy().astype(float)
    c = dy[fields].to_numpy().astype(float)
    np.testing.assert_allclose(a, c, rtol=1e-9, atol=1e-10, equal_nan=True)
    return len(x), float(np.nanmax(np.abs(a - c)))


def previous(tables):
    checked = []

    def assert_same(tag, kind, old, current, keys, fields):
        z = old[old.tag == cat.ALIAS[tag]]
        if z.empty:
            return
        x = current[current.tag == tag]
        if kind == "annual":
            key = z[["origin", "mode"]].drop_duplicates()
            x = x.merge(key, on=["origin", "mode"])
        n, diff = compare(z, x, keys.split(), fields.split())
        checked.append(dict(tag=tag, table=kind, rows=n, max_diff=diff, metrics=fields))

    for tags, name in ((list(b.TAGS), "annual"), (["Original", "GK"], "lean")):
        old = checks.frame(name)
        for tag in tags:
            assert_same(
                tag,
                "annual",
                old,
                tables["annual"],
                "origin mode year",
                "n w win gain cumulative dd vol sharpe mean_gross bought days multi carry",
            )
    old = checks.frame("lean_days")
    for tag in ("Original", "GK"):
        assert_same(
            tag,
            "ledger",
            old,
            tables["ledger"],
            "day",
            "nav cash held bought sold won gross",
        )
    old = checks.frame("trades")
    for tag in b.TAGS:
        assert_same(
            tag,
            "trades",
            old,
            tables["parts"],
            "signal symbol buy sell",
            "paid bid exit_price ask stock used duration",
        )
    return pd.DataFrame(checked)


def trimmed(g, first):
    """把之前已经建立的持仓和盈亏历史带入窗口，只将起点的总权益归一。"""
    h = g.loc[g.index >= first].copy()
    loc = g.index.searchsorted(first)
    last = g.nav.iloc[loc - 1] if loc else 1.0
    for k in ("nav", "cash", "used", "release"):
        h[k] /= last
    h["dd"] = 1.0 - h.nav / h.nav.cummax().clip(lower=1.0)
    return h


def record(a, early, q, opts):
    annual = []
    started = []
    paths = {}
    meta = []
    named = cat.names(q, opts)
    for origin in (b.G, b.MAIN, b.R, START, EARLY):
        data = early if origin == EARLY else a
        modes = SCENES if origin == b.G else b.MODES[:2] if origin == EARLY else b.MODES
        print("独立启动", origin, len(modes), "种估价", flush=True)
        for mode in modes:
            for tag in named:
                if (origin != b.G and cat.moving(tag, opts)) or (
                    tag not in cat.PROBES
                    and (origin != b.G or mode not in (*b.MODES, "joint", "late"))
                ):
                    continue
                g, c = view(data, q, opts, tag, origin, mode)
                head = dict(tag=tag, origin=origin, mode=mode)
                annual.extend(dict(**head, **z) for z in metrics.years(g))
                meta.append(dict(**head, **c))
                if origin == b.G and mode == "matched":
                    paths[tag] = g
                if origin in (START, b.MAIN, b.G) and mode in (
                    "matched",
                    "direct",
                    "joint",
                ):
                    for cut in (b.G, b.R):
                        if origin >= cut:
                            continue
                        started.extend(
                            dict(**head, since=cut, **z)
                            for z in metrics.years(trimmed(g, cut))
                        )
    daily = pd.concat(
        [g[DAILY].assign(tag=k).reset_index() for k, g in paths.items()],
        ignore_index=True,
    )
    return paths, dict(
        annual=pd.DataFrame(annual),
        carry=pd.DataFrame(started),
        ledger=daily,
        overlap=pd.DataFrame(meta),
    )


def run(a, f, q, opts):
    from . import clocks

    early, ef = b.rebuild(True)
    early, _ = separate.shapes(early, ef, q)
    q, opts = cat.extend(q, opts, f)
    assert list(ef.columns) == list(f.columns)
    paths, result = record(a, early, q, opts)
    result["policy"] = cat.policy(q, opts, f)
    print("核对独立 Python 成交、逐批归并与分钟路径。", flush=True)
    result.update(traces.detail(a, q, opts, paths))
    result["validation"] = previous(result)
    result.update(clocks.run(a, f, q, opts))
    return result, set(
        "ledger orders parts decisions marks corr_check comparison prefix grid_ledger".split()
    )

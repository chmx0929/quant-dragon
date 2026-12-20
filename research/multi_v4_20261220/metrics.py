"""账户年报及风险效率。日胜负可同时多笔，按卖出笔数相加。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .engine import sim
from .rules import REF, SCENES
from .universe import MAIN, OLD, PRIOR, G, R


def measure(g, prev=1.0, last=0):
    y = np.r_[prev, g.nav.to_numpy(float)]
    d = np.r_[last, g.index.to_numpy(int)]
    z = y[1:] / y[:-1] - 1
    duration = len(z)
    top = np.maximum.accumulate(y)
    draw = 1 - y / top
    j = int(draw.argmax())
    i = np.flatnonzero(y[: j + 1] == top[j])[-1]
    end = np.flatnonzero(y[j:] >= top[j])
    cagr = (y[-1] / prev) ** (242 / duration) - 1
    v = np.std(z, ddof=1) * np.sqrt(242) if duration > 1 else 0.0
    downside = np.sqrt(242 * np.mean(np.minimum(z, 0) ** 2))
    tail = np.sort(z)[: int(np.ceil(0.05 * duration))].mean()
    n = int(g.sold.sum())
    w = int(g.won.sum())
    return dict(
        first=d[1],
        last=d[-1],
        n=n,
        w=w,
        win=w / n if n else np.nan,
        gain=y[-1] / prev - 1,
        cumulative=y[-1] - 1,
        dd=draw[j],
        peak=d[i],
        trough=d[j],
        recovered=d[j + end[0]] if len(end) else 0,
        orders=int(g.orders.sum()),
        bought=int(g.bought.sum()),
        carry=int(g.held.iloc[-1]),
        delays=int(g.delayed.sum()),
        days=duration,
        yearly=cagr,
        vol=v,
        sharpe=z.mean() * 242 / v if v > 1e-10 else np.nan,
        downside=downside,
        sortino=z.mean() * 242 / downside if downside > 1e-10 else np.nan,
        calmar=cagr / draw[j] if draw[j] > 1e-10 else np.nan,
        worst=z.min(),
        es=tail,
        mean_gross=g.gross.mean(),
        max_gross=g.gross.max(),
        avg_cash=g.cash.div(g.nav).mean(),
        multi=int((g.held >= 2).sum()),
        held=int((g.held > 0).sum()),
        max_held=int(g.held.max()),
        extra=int(g.added.sum()),
        both=int(((g.bought > 0) & (g.sold > 0)).sum()),
        sell_cluster=int((g.sold >= 2).sum()),
        water=int(
            np.diff(np.r_[-1, np.flatnonzero(draw < 1e-12), len(draw)]).max() - 1
        ),
    )


def years(f):
    out = [dict(year=0, **measure(f))]
    p = 1.0
    d = 0
    for y, g in f.groupby(f.index // 10000):
        out.append(dict(year=y, **measure(g, p, d)))
        p = g.nav.iloc[-1]
        d = g.index[-1]
    assert out[0]["n"] == sum(v["n"] for v in out[1:])
    assert out[0]["w"] == sum(v["w"] for v in out[1:])
    assert max(v["dd"] for v in out[1:]) <= out[0]["dd"] + 1.0e-11
    np.testing.assert_allclose(
        np.prod([1 + v["gain"] for v in out[1:]]),
        1 + out[0]["gain"],
        atol=1.0e-11,
        rtol=1e-10,
    )
    return out


def validate(f, val):
    r = measure(f)
    for key in ("gain", "dd", "win", "n", "vol", "sharpe", "multi", "worst"):
        if np.isfinite(r[key]):
            np.testing.assert_allclose(
                r[key], val[key], atol=1e-10, rtol=1e-10, err_msg=key
            )
    assert f.cash.min() >= -1.0e-10 and f.gross.max() < 1 + 1.0e-10
    assert np.all(f.held == (f.bought - f.sold).cumsum())
    assert (f.sold.cumsum() <= f.bought.cumsum().shift(fill_value=0)).all()
    np.testing.assert_allclose(f.cash, 1 + (f.release - f.used).cumsum(), atol=1.0e-10)
    assert np.all(f.used <= f.cash.shift(fill_value=1) + 1.0e-10)
    assert np.all(f.fraction * f.nav <= f.cash + 1.0e-10)
    assert np.all(f.used <= (f.fraction * f.nav).shift(fill_value=0) + 1.0e-10)


def prior(annual):
    old = pd.read_csv(PRIOR / "annual.csv").replace({"tag": {"half_steady": "S"}})
    old = old[old.tag.isin(OLD)]
    keys = ["origin", "mode", "tag", "year"]
    origin = old.set_index(keys)
    frame = annual.set_index(keys).loc[origin.index]
    cols = "first last n w win gain cumulative dd orders bought carry delays".split()
    np.testing.assert_allclose(
        frame[cols], origin[cols], atol=1.0e-9, rtol=1.0e-10, equal_nan=True
    )
    z = (frame[cols] - origin[cols]).abs().max(axis=1).reset_index(name="max_error")
    return z


def reports(a, early, q):
    annual = []
    ledgers = []
    carry = []
    checks = []
    stress = []
    for tag, r in q.items():
        for s in (20110101, MAIN, G, R):
            if isinstance(r, dict) and s < G:
                continue
            t = early.tape if s < 20170101 else a.tape
            for mode in ("matched", "direct"):
                f, res = sim(t, r, s, mode)
                validate(f, res)
                annual.extend(dict(tag=tag, origin=s, mode=mode, **v) for v in years(f))
                if s == MAIN:
                    prev = f.loc[: G - 1].iloc[-1]
                    carry.append(
                        dict(
                            tag=tag,
                            mode=mode,
                            **measure(f.loc[G:], prev.nav, prev.name),
                        )
                    )
                if s == G:
                    ledgers.append(f.reset_index().assign(tag=tag, mode=mode))
        for s in (MAIN, G, R):
            if isinstance(r, dict) and s < G:
                continue
            for mode in SCENES:
                f, res = sim(a.tape, r, s, mode)
                stress.append(dict(tag=tag, origin=s, mode=mode, **measure(f)))
    annual = pd.DataFrame(annual)
    if set(REF) <= set(q):
        checks = prior(annual)
    out = dict(
        annual=annual,
        ledger=pd.concat(ledgers, ignore_index=True),
        carry=pd.DataFrame(carry),
        stress=pd.DataFrame(stress),
    )
    if len(checks):
        out["prior"] = checks
    return out

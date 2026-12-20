"""不同子账户只共享总本金。空仓后才复位，不借用未到账的卖款。相同股票合并算胜负。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .audit import slow
from .counterfactual import remove
from .engine import sim
from .execution import intraday
from .metrics import years
from .rules import STRESS
from .universe import MAIN, G, R

DUOS = (
    ("S", "W"),
    ("D2", "W"),
    ("v4", "W"),
    ("S", "D2"),
    ("S", "MixSolo"),
    ("MixAll", "W"),
    ("MixAll", "MixSolo"),
    ("MixAll", "MixTogether"),
    ("MixDelta", "MixSolo"),
    ("MixOnlyD2", "MixSolo"),
    ("joint_Protect", "MixSolo"),
    ("joint_Protect", "MixTogether"),
)


@dataclass
class Part:
    path: pd.DataFrame
    lots: pd.DataFrame
    marks: pd.DataFrame
    positions: np.ndarray
    actual: np.ndarray


def run(a, r, s, mode, shock):
    g, y = slow(a, r, s, mode, shock=shock)
    fast, _ = sim(a.tape, r, s, mode, shock=shock)
    np.testing.assert_allclose(g, fast, atol=1e-9, rtol=1e-9)
    return pack(a, g, y)


def pack(a, g, y):
    lots = y["trades"]
    if len(y["unclosed"]):
        openpos = y["unclosed"].assign(sell=0, stock=0.0)
        lots = pd.concat([lots, openpos], ignore_index=True)
    marks = y["marks"]
    active = np.zeros((len(g), len(a.names)), np.uint8)
    own = marks[~marks.sell]
    active[g.index.searchsorted(own.day), own.c] = 1
    np.testing.assert_array_equal(g.held, active.sum(axis=1))
    return Part(g, lots, marks, active, g.orders.to_numpy().astype(bool))


def align(a, q, left_tag, r, s, mode, shock=None, cache=None):
    """只拦截最早冲突日的新增，之后按完整成交时钟重跑。该决定只依赖前一晚已持的证券。"""
    if cache is None:
        cache = {}
    req = {
        k: np.zeros((len(a.tape.day), 2), np.int32) if shock is None else shock.copy()
        for k in (left_tag, r)
    }
    cur = {}

    def refresh(k):
        key = (k, s, mode)
        if shock is None and not req[k].any() and key in cache:
            return cache[key]
        p = run(a, q[k], s, mode, req[k])
        if shock is None and not req[k].any():
            cache[key] = p
        return p

    cur[left_tag] = refresh(left_tag)
    cur[r] = refresh(r)
    offset = a.tape.day.searchsorted(s)
    curr = a.tape.code[offset:]
    j = np.arange(len(curr))
    prevented = {left_tag: set(), r: set()}
    t = -1
    for _ in range(len(curr)):
        block = []
        for u, v in ((left_tag, r), (r, left_tag)):
            mask = (curr >= 0) & cur[u].actual & (cur[v].positions[j, curr] > 0)
            days = np.flatnonzero(mask)
            block.extend((int(d), u) for d in days if int(d) not in prevented[u])
        if not block:
            return cur[left_tag], cur[r], sum(len(m) for m in prevented.values())
        when, u = min(block)
        assert when >= t
        t = when
        prevented[u].add(when)
        if offset + t + 1 < len(a.tape.day):
            req[u][offset + t + 1, 0] = -1
            cur[u] = refresh(u)
            assert cur[u].path.bought.iloc[t + 1] == 0
    raise AssertionError("冲突未消除")


def combine(x, y, w, reset):
    n = len(x.path)
    prevx = x.path.nav.shift(fill_value=1.0).to_numpy()
    prevy = y.path.nav.shift(fill_value=1.0).to_numpy()
    flat = (x.path.held + y.path.held).shift(fill_value=0).to_numpy() == 0
    take = ((x.path.orders + y.path.orders).shift(fill_value=0) > 0).to_numpy()
    a = np.full(n, float(w))
    b = np.full(n, 1.0 - w)
    if reset:
        for i in np.flatnonzero(flat & take):
            total = prevx[i] * a[i] + prevy[i] * b[i]
            a[i:] = total * w / prevx[i]
            b[i:] = total * (1.0 - w) / prevy[i]
    g = x.path.copy()
    for col in ["nav", "cash", "release", "used"]:
        g[col] = a * x.path[col] + b * y.path[col]
    g["gross"] = 1.0 - g.cash / g.nav
    g["held"] = np.maximum(x.positions, y.positions).sum(axis=1)
    g["dd"] = 1 - g.nav / g.nav.cummax().clip(lower=1)
    g["orders"] = x.path.orders + y.path.orders
    g["bought"] = np.maximum(x.path.bought, y.path.bought)
    g["added"] = 0
    g["delayed"] = x.path.delayed + y.path.delayed
    g["worst"] = g.nav / g.nav.shift(fill_value=1) - 1
    frames = []
    for k, (p, u) in enumerate(((x, a), (y, b))):
        v = p.lots
        h = u[g.index.searchsorted(v.buy)]
        done = v.sell > 0
        assert (h > 0).all()
        np.testing.assert_allclose(
            h[done], u[g.index.searchsorted(v.sell[done])], atol=1.0e-10
        )
        frames.append(
            pd.DataFrame(
                dict(
                    buy=v.buy,
                    sell=v.sell,
                    symbol=v.symbol,
                    name=v.name,
                    cost=v.used * h,
                    pnl=v.used * h * v.stock,
                    leg=k,
                    unfinished=~done,
                )
            )
        )
    deals = pd.concat(frames, ignore_index=True)
    # 账户对同批委托按实际投入加权，只在最后一部分退出时记一次胜负。
    unique = deals.groupby(["buy", "symbol", "name"], as_index=False).agg(
        sell=("sell", "max"),
        cost=("cost", "sum"),
        pnl=("pnl", "sum"),
        pieces=("leg", "size"),
        unfinished=("unfinished", "max"),
    )
    assert unique.buy.is_unique and len(unique) == g.bought.sum()
    unique.loc[unique.unfinished, "sell"] = 0
    unique["return"] = np.where(unique.unfinished, np.nan, unique.pnl / unique.cost)
    closed = unique[~unique.unfinished]
    record = (
        closed.assign(win=closed["return"] > 1.0e-11)
        .groupby("sell")
        .win.agg(["sum", "size"])
        .reindex(g.index, fill_value=0)
    )
    g["sold"] = record["size"]
    g["won"] = record["sum"]
    assert np.all(g.used <= g.cash.shift(fill_value=1) + 1.0e-10)
    np.testing.assert_allclose(g.cash, 1.0 + (g.release - g.used).cumsum(), atol=1.0e-9)
    assert g.cash.min() >= -1.0e-10
    assert int(g.held.iloc[-1]) == unique.unfinished.sum()
    return g, unique, (a, b)


def detail(a, x, y, g, weights):
    parts = []
    for p, h in zip((x, y), weights, strict=True):
        v = p.marks.copy()
        u = h[g.index.searchsorted(v.day)]
        for k in ("units", "start_value", "end_value", "cashflow", "pnl"):
            v[k] *= u
        parts.append(v)
    marks = pd.concat(parts, ignore_index=True)
    return intraday(a, g, marks)


def duo(a, q):
    results = []
    lots = []
    intr = []
    key = []
    daily = []
    for s in (G, MAIN, R):
        for mode in STRESS:
            cache = {}
            for left_tag, r in DUOS:
                tag = left_tag + "+" + r
                x, y, conflicts = align(a, q, left_tag, r, s, mode, cache=cache)
                for w in (0.25, 0.5, 0.75):
                    for reset in (True, False):
                        g, z, weights = combine(x, y, w, reset)
                        results.extend(
                            dict(
                                tag=tag,
                                origin=s,
                                mode=mode,
                                part=w,
                                reset=reset,
                                conflicts=conflicts,
                                split_orders=int((z.pieces > 1).sum()),
                                **u,
                            )
                            for u in years(g)
                        )
                        if s == G and mode == "matched" and w == 0.5 and reset:
                            lots.append(z.assign(tag=tag))
                            daily.append(
                                g[
                                    [
                                        "nav",
                                        "cash",
                                        "gross",
                                        "held",
                                        "sold",
                                        "won",
                                        "bought",
                                        "used",
                                        "release",
                                    ]
                                ]
                                .reset_index()
                                .assign(tag=tag)
                            )
                            intr.append(dict(tag=tag, **detail(a, x, y, g, weights)))
                            top = (
                                z[z["return"].notna()]
                                .assign(
                                    scaled=z.pnl
                                    / g.nav.shift(fill_value=1)
                                    .reindex(z.buy)
                                    .to_numpy()
                                )
                                .nlargest(3, "scaled")
                            )
                            for name, days in [
                                ("key", [20260512]),
                                ("both", [20260512, 20250819]),
                                ("top3", top.buy.to_list()),
                            ]:
                                u, v, c = align(
                                    a, q, left_tag, r, s, mode, remove(a.tape, days)
                                )
                                book, h, _ = combine(u, v, w, reset)
                                key.append(
                                    dict(
                                        tag=tag,
                                        event=name,
                                        skip="|".join(map(str, days)),
                                        **years(book)[0],
                                    )
                                )
    return dict(
        duo=pd.DataFrame(results),
        duo_trades=pd.concat(lots, ignore_index=True),
        duo_intraday=pd.DataFrame(intr),
        duo_removed=pd.DataFrame(key),
        duo_ledger=pd.concat(daily, ignore_index=True),
    )

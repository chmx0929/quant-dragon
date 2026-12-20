"""重建限价真实可穿过的首分钟区间。与日线边界、独立 Python 实现交叉核对。

选股及冻结额度不读分钟。这里只在订单存在且到达交易日后查询。成交证据仍不能证明排队。
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from numba import njit

from research.rotation_v4_20261220 import engine as old

from .. import account, bounds, ledger, performance
from .. import common as c
from ..inputs import DIRECT, FIRST, OLD
from . import library as lib
from . import regimes

BIDS = (0, 10, 20, 25, 30, 40, 45, 50, 55, 60, 70, 100)
ASKS = (-1, 0, 25, 40, 60)
SLOTS = 8
# 0 首分钟不利界，1 首分钟开价，2 第五根穿价，3 跳前五分钟再要求五根，
# 4 跳开盘、尾盘各半小时，5 十根，6 只认开盘买，7 只认开盘卖。
MODES = {
    "minute": (0, 0),
    "bar": (1, 0),
    "fifth": (2, 0),
    "delay": (3, 0),
    "core": (4, 0),
    "tenth": (5, 0),
    "open_buy": (6, 0),
    "open_sell": (7, 0),
    "miss_open": (8, 0),
    "miss_open5": (9, 0),
    "minute_late": (0, 1),
    "delay_late": (3, 1),
    "no_auction_late": (9, 1),
}


@njit
def lookup(dep, raw, ref, upper, floor):
    for slot in range(len(BIDS) + len(ASKS)):
        buy = slot < len(BIDS)
        if buy:
            bp = BIDS[slot]
            q = min(upper - 1, (ref * (10000 - bp) - 1) // 10000)
        else:
            bp = ASKS[slot - len(BIDS)]
            q = (
                floor
                if bp < 0
                else max(floor, min(upper - 1, (ref * (10000 + bp) + 9999) // 10000))
            )
        index = 8 + SLOTS * slot
        dep[index] = q
        n = short = core = 0
        for j in range(len(raw)):
            time, op, hi, lo = (
                int(raw[j, 0]),
                int(raw[j, 1]),
                int(raw[j, 2]),
                int(raw[j, 3]),
            )
            if lo >= q if buy else hi <= q:
                continue
            bound = min(q, hi) if buy else max(q, lo)
            n += 1
            if n == 1:
                dep[index + 1] = bound
                dep[index + 2] = min(q, op) if buy else max(q, op)
            if n == 5:
                dep[index + 3] = bound
            if n == 10:
                dep[index + 6] = bound
            if 935 < time <= 1456:
                short += 1
                if short == 5:
                    dep[index + 4] = bound
            if 1000 < time <= 1430:
                core += 1
                if core == 5:
                    dep[index + 5] = bound
        dep[index + 7] = n


def expanded(src, raw):
    t = src.t
    assert t.depth.shape[-1] == 8
    d = np.zeros((*t.depth.shape[:2], 8 + SLOTS * (len(BIDS) + len(ASKS))), np.int32)
    d[:, :, :8] = t.depth
    by_code = {k: i for i, k in enumerate(src.names)}
    for key, r in raw.items():
        code, day = key.rsplit("_", 1)
        i = src.lo(int(day))
        if (
            i < src.lo(FIRST)
            or i >= len(src.days)
            or src.days[i] != int(day)
            or code not in by_code
        ):
            continue
        j = by_code[code]
        assert np.all(np.diff(r[:, 0]) > 0)
        quote, upper, lower = map(int, t.bars[i, j, [0, 5, 6]])
        if 0 < lower < quote < upper:
            lookup(d[i, j], r, quote, upper, lower)
    return replace(src, feed=src.feed._replace(t=t._replace(depth=d)))


@njit
def estimate(t, i, c, mode, buy, bp, fail, restriction):
    # 原规则先核准涨跌停、交易资格、严格穿价等。成交资格不能由本函数放宽。
    q, x = old.match(t, i, c, 0, buy, bp, fail, restriction)
    if x <= 0:
        return q, x
    op = int(t.bars[i, c, 1])
    direct = t.bars[i, c, 12] and (op < q if buy else op > q)
    if direct and mode < 8:
        return q, x
    if (mode == 6 and buy) or (mode == 7 and not buy):
        return q, 0
    index = -1
    if buy:
        for j, k in enumerate(BIDS):
            if k == bp:
                index = 8 + j * SLOTS
    else:
        for j, k in enumerate(ASKS):
            if k == bp:
                index = 8 + (j + len(BIDS)) * SLOTS
    assert index > 0
    a = t.depth[i, c]
    if not a[index]:
        return q, 0
    assert a[index] == q
    choice = 0 if mode in (6, 7, 8) else (2 if mode == 9 else mode)
    return q, int(a[index + 1 + choice])


def pricing(mode):
    return MODES[mode]


# 保留原账户代码和判断顺序，仅在私有函数对象中替换撮合。两代账户使用同一价表。
ENGINE = njit(bounds.local(account.trade.py_func, match=estimate))
V0 = njit(bounds.local(old.trade.py_func, match=estimate))
FAST = bounds.local(account.run, trade=ENGINE, mode_arg=pricing)
PREV = bounds.local(old.run, trade=V0, mode_arg=pricing)


@njit
def group(feed, book, funds, lo, mode, lag, ev, stats):
    ids = (feed.t.leg == 1).astype(np.int32)
    y = np.empty((0, 0))
    blank = np.empty((0, 0, 0))
    trial = np.empty(0)
    for j in range(len(book)):
        ENGINE(
            feed,
            book[j],
            funds[j],
            ids,
            lo,
            len(ids),
            mode,
            lag,
            ev,
            stats[j],
            y,
            blank,
            blank,
            trial,
        )


def compute(x, par, b, mode):
    z = np.empty((len(par[0]), len(account.NAMES)))
    group(x.feed, *par, x.lo(b), *MODES[mode], account.faults(x.t), z)
    assert np.isfinite(z).all()
    return np.column_stack([np.log1p(z[:, 0]), z[:, [1, 2, 4, 6]]])


def study(panels, raw, b, out, refs):
    for k, (s, p) in panels.items():
        fn = PREV if k in OLD else FAST
        for mode in MODES:
            if b != DIRECT and mode in ("open_buy", "open_sell"):
                continue
            st, y, *_ = fn(s, p, b, mode)
            g = c.derive(y)
            info = dict(tag=k, start=b, mode=mode)
            row = performance.note(st, g, **info)
            out["summary"].append(row)
            out["annual"].extend(ledger.annual(k, g, start=b, mode=mode))
            if mode in ("minute", "minute_late", "bar"):
                mark = {
                    "minute": "all",
                    "minute_late": "bound_late",
                    "bar": "bar_open",
                }[mode]
                v = refs[
                    (refs.tag == k) & (refs.start == b) & (refs.bound == mark)
                ].iloc[0]
                for field in ("gain", "dd", "win", "sharpe", "n", "mean_gross"):
                    assert abs(v[field] - row[field]) < 1e-8, (k, b, mode, field)
            if mode in ("minute", "fifth", "miss_open", "delay"):
                out["nav"].append(
                    g[["nav", "dd", "cash", "held", "sold", "won"]]
                    .rename_axis("day")
                    .reset_index()
                    .assign(**info)
                )
    print("分钟对齐", b, flush=True)


def breakdown(panels, b, out):
    raw, v4 = panels["v4"]
    for k in regimes.CHOICES:
        s, p = panels[k]
        x = regimes.base(s)
        par = regimes.matrix(x, p)
        for mode in ("minute", "bar", "fifth", "delay", "miss_open", "minute_late"):
            z = compute(x, par, b, mode)
            for ix, run, inp, plan in [(0, PREV, raw, v4), (regimes.N - 1, FAST, s, p)]:
                st = run(inp, plan, b, mode)[0]
                np.testing.assert_allclose(
                    z[ix],
                    [np.log1p(st.gain), st.dd, st.win, st.sharpe, st.gross],
                    atol=1e-10,
                    rtol=0,
                )
            info = dict(tag=k, start=b, mode=mode)
            for name, v in regimes.differences(z):
                out["allocation"].append(
                    dict(
                        component=name,
                        **info,
                        **dict(zip(regimes.METRICS, v, strict=True)),
                    )
                )
            out["totals"].append(
                dict(
                    **info,
                    base=np.expm1(z[0, 0]),
                    gain=np.expm1(z[regimes.N - 1, 0]),
                    **dict(zip(regimes.METRICS, z[regimes.N - 1] - z[0], strict=True)),
                )
            )
    print("首根、延卖和撤掉开盘的收益分解", b, flush=True)


def run(data, raw, config, refs):
    q = expanded(c.strict(data), raw)
    panels = {k: (s, p) for k, s, p in lib.books(q, config)}
    out = c.collection()
    for b in lib.CUTS:
        study(panels, raw, b, out, refs)
        breakdown(panels, b, out)
    return c.join(out)

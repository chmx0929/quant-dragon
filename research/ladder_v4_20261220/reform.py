"""分离注册制前预热与账户起点。时钟扰动只作用于已确定的委托。"""

from __future__ import annotations
from copy import copy
from itertools import product
import numpy as np
import pandas as pd
from numba import njit, prange
from research.auction_v4_20261219.guarded import march
from research.board_v4_20261220.accounts import daily, summary, brief
from .signals import G, MAIN, R, V, H, S, B, adapt, mood
from .focus import TARGETS
from .market import flow, Tape

TESTS = (V, H, S, B, "C", "D", "K", "Q", "W")


def reform(p, u, q):
    """只保留注册制后的股票日，原先封住的股票从首日重新数板。"""
    lo = u.days.searchsorted(G)
    part = copy(p)
    part.days = part.days[lo:]
    part.valid = part.valid[lo:]
    part.f = part.f[lo:]
    part.arrays = {k: v[lo:] for k, v in part.arrays.items()}
    fresh = flow(part)
    assert fresh.iloc[0].prior == 0 and fresh.iloc[0].second_plus == 0
    tape = Tape(fresh)
    x = tape.state(3, 120)
    m = u.m.iloc[lo:]
    full = mood(m, 1 - np.mean(x, axis=1))
    tests = {}
    for name in ("from_reform", "complete_omit", "complete_original"):
        score = full.copy()
        if name != "from_reform":
            y = u.ratings["omit" if name == "complete_omit" else "original"][lo:]
            # 首日的昨日队列为空，待完全离开 3 + 120 天的窗口后才替换。
            score[:123] = y[:123]
        gate = (score >= 70) & (m["count"].to_numpy() >= 80)
        u.prepare(name, np.r_[np.zeros(lo, bool), gate])
        for tag in ("C", "D", "Q", "K"):
            _, cond, keep, w, h, c = TARGETS[tag]
            data = tape.state(w, h)
            weak = data + 1e-12 >= c / 100
            mask = (
                (weak[:, 3] & (weak[:, 1] | weak[:, 4]))
                if cond == "fail"
                else weak.sum(axis=1) >= 3
            )
            mask &= np.isfinite(data).all(axis=1)
            if tag == "C":
                mask[:] = False
            if name != "from_reform":
                mask[: w + h] = False
            tests[name, tag] = adapt(
                u.books[name], u.budgets[name], keep, np.r_[np.zeros(lo, bool), mask]
            )
    first = u.days[lo + 260]
    rows = []
    for mode in ("matched", "direct"):
        for tag in TESTS:
            src = q[tag]
            frame = daily(src, MAIN, mode)
            keep = frame.loc[G:]
            prior = frame.loc[frame.index < G].iloc[-1]
            rows.append(
                dict(
                    tag=tag,
                    sample="carry",
                    mode=mode,
                    **summary(keep, prior.nav, prior.name),
                )
            )
            for stop in (20240101, 20250101, 20260101, None):
                f = daily(src, G, mode, stop)
                rows.append(
                    dict(
                        tag=tag,
                        sample="post" if stop is None else str(stop // 10000 - 1),
                        mode=mode,
                        **summary(f),
                    )
                )
            rows.append(
                dict(
                    tag=tag,
                    sample="post_260",
                    mode=mode,
                    **summary(daily(src, first, mode)),
                )
            )
        for (name, tag), src in tests.items():
            rows.append(
                dict(tag=tag, sample=name, mode=mode, **summary(daily(src, G, mode)))
            )
    return pd.DataFrame(rows)


@njit(cache=True, parallel=True)
def simulate(days, bars, plans, cool, calm, lo, rules, miss, scope):
    m, n = miss.shape
    out = np.empty((m, len(plans), 5))
    for i in prange(m):
        shock = np.zeros((len(days), 3))
        for t in range(n):
            if miss[i, t]:
                shock[t + lo, 0] = 1.0
                if scope:
                    shock[t + lo, 2] = 1.0
        for q in range(len(plans)):
            x = march(
                days, bars, plans[q], cool, calm, lo, len(days), rules[q], 0, shock
            )
            win = 0.0
            num = 0.0
            dd = 0.0
            for j in range(len(x)):
                win += x[j, 4]
                num += x[j, 3]
                dd = max(dd, x[j, 2])
            out[i, q, 0] = x[-1, 0] - 1
            out[i, q, 1] = dd
            out[i, q, 2] = win / max(1.0, num)
            out[i, q, 3] = num
            out[i, q, 4] = x[-1, 6]
    return out


def outages(u, q, n=4096):
    plans = np.stack([q[k][1][0].p for k in TESTS])
    rules = np.array([q[k][1][1] for k in TESTS], float)
    a = u.a
    rows = []
    rng = np.random.default_rng(2026122010)
    for start in (G, R):
        lo = u.days.searchsorted(start)
        width = len(u.days) - lo
        uniform = rng.random((n, width + 2))
        for (p, span), scope in product(
            ((0.01, 1), (0.05, 1), (0.1, 1), (0.05, 3)), (False, True)
        ):
            raw = uniform < 1 - (1 - p) ** (1 / span)
            miss = np.logical_or.reduce(
                [raw[:, 2 - d : width + 2 - d] for d in range(span)]
            )
            z = simulate(
                a.days, a.x.bars, plans, a.cool, a.calm, lo, rules, miss, scope
            )
            assert np.isfinite(z).all()
            for j, tag in enumerate(TESTS):
                gain, dd, win, trades, carry = z[:, j, :].T
                shock = np.zeros((len(a.days), 3))
                shock[lo:, 0] = miss[0]
                if scope:
                    shock[lo:, 2] = miss[0]
                ref = brief(q[tag], start, shock=shock)
                np.testing.assert_allclose(
                    z[0, j],
                    [ref[f] for f in ("gain", "dd", "win", "n", "held")],
                    atol=1e-10,
                )
                for base in (V, S, "C"):
                    bench = z[:, TESTS.index(base)]
                    better = gain > bench[:, 0] + 1e-10
                    safer = dd < bench[:, 1] - 1e-10
                    rel = (1 + gain) / (1 + bench[:, 0]) - 1
                    rows.append(
                        dict(
                            start=start,
                            tag=tag,
                            base=base,
                            p=p,
                            span=span,
                            sell=scope,
                            draws=n,
                            outage=miss.mean(),
                            med=np.median(gain),
                            q05=np.quantile(gain, 0.05),
                            q95=np.quantile(gain, 0.95),
                            win=np.median(win),
                            trades=np.median(trades),
                            dd=np.median(dd),
                            dd95=np.quantile(dd, 0.95),
                            end_held=carry.sum(),
                            mid_relative=np.median(rel),
                            relative_low=np.quantile(rel, 0.05),
                            relative_high=np.quantile(rel, 0.95),
                            better=better.sum(),
                            safer=safer.sum(),
                            both=(better & safer).sum(),
                            all3=(better & safer & (win + 1e-10 >= bench[:, 2])).sum(),
                        )
                    )
    return pd.DataFrame(rows)


def evidence(q, tickets):
    rows = []
    delays = []
    for s, tag in product((MAIN, G, R), TESTS):
        f = daily(q[tag], s)
        a = q[tag][1][0]
        for side in (0, 2):
            h = tickets[
                (tickets.start == s) & (tickets.tag == tag) & (tickets.slot == side)
            ]
            filled = h.opening
            behind = ~filled
            assert len(h) == (f.bought if side == 0 else f.sold).sum()
            missing = behind & (h.bars < 0)
            thin = behind & (h.bars >= 0) & (h.bars < 5)
            normal = behind & (h.bars >= 5)
            assert (filled | missing | thin | normal).all()
            rows.append(
                dict(
                    start=s,
                    tag=tag,
                    side=side,
                    orders=int(
                        f.order.sum() if side == 0 else f.sold.sum() + f.deferred.sum()
                    ),
                    filled=len(h),
                    opening=filled.sum(),
                    proxy=(filled & (h.day < R)).sum(),
                    recent=(filled & (h.day >= R)).sum(),
                    min5=normal.sum(),
                    below5=thin.sum(),
                    missing=missing.sum(),
                    open_unverified=(~h.matched).sum(),
                    adverse_pricing=f.loc[h.day, "verify"].sum(),
                    raised=h.raised.sum(),
                    min_extra=h.extra.min(),
                )
            )
        for day, row in f[f.deferred > 0].iterrows():
            sid = abs(int(row.sid))
            t = a.days.searchsorted(day)
            bars = a.x.bars
            values = bars.values[t, bars.index[sid, 1]]
            ref, op, hi, lo, close, cap, lower = values[:7]
            delays.append(
                dict(
                    start=s,
                    tag=tag,
                    day=day,
                    code=a.x.stocks[sid],
                    ask=row.ask,
                    price_upper=hi,
                    floor=lower,
                    raised=row.ask > lower > 0,
                    sealed=bool(hi == lower and lo == lower and lower > 0),
                    stopped=op <= 0,
                    wait=row.late,
                )
            )
    return dict(fills=pd.DataFrame(rows), delays=pd.DataFrame(delays))

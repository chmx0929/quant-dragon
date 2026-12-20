"""先固定其他输入再拆开最高板、价格源、时点、门槛与个股影响。"""

from __future__ import annotations

from itertools import product
import numpy as np
import pandas as pd
from .signals import MAIN, G, R, B, S, Universe, GATES, mood
from .focus import TARGETS, candidate, series
from .market import CORE, flow, events
from research.board_v4_20261220.accounts import brief, daily
from research.regime_v4_20261219.panel import restore
from research.board_v4_20261220.nationwide import broken
from research.board_v4_20261220.prices import data

FOCUS = ("C", "K", "Q", "D", "P")


def compare(control, name, design, output, tags=FOCUS):
    for tag in tags:
        for s in (MAIN, G, R):
            base = control[tag]
            item = design[tag]
            old = daily(base, s)
            new = daily(item, s)
            assert np.array_equal(old.index, new.index)
            changed = (old.bought > 0) & ((new.bought == 0) | (old.sid != new.sid))
            moved = (new.bought > 0) & ((old.bought == 0) | (old.sid != new.sid))
            size = (
                (old.bought > 0)
                & (new.bought > 0)
                & (old.sid == new.sid)
                & (abs(old.fraction.shift(1) - new.fraction.shift(1)) > 1e-12)
            )
            output.append(
                dict(
                    source=name,
                    tag=tag,
                    start=s,
                    missing=changed.sum(),
                    new=moved.sum(),
                    budget=size.sum(),
                    relative=new.nav.iat[-1] / old.nav.iat[-1] - 1,
                    **brief(item, s),
                )
            )


def sources(u, q, panel=None):
    p = restore(False) if panel is None else panel
    checks = []
    m = u.m
    votes = []

    def save(uu, label):
        tests = {k: candidate(uu, k) for k in FOCUS}
        compare(q, label, tests, checks)
        for k in FOCUS:
            old = series(u, k)
            new = series(uu, k)
            for s in (MAIN, G, R):
                ix = u.days >= s
                votes.append(
                    dict(
                        source=label,
                        start=s,
                        tag=k,
                        dates=ix.sum(),
                        changed=np.count_nonzero(
                            (abs(new.astype(float) - old) > 1e-12) & ix
                        ),
                        market=np.count_nonzero(
                            (
                                u.books["strength"].p[:, 0]
                                != uu.books["strength"].p[:, 0]
                            )
                            & ix
                        ),
                        plan=np.count_nonzero(
                            (q[k][0].p[:, 0] != tests[k][0].p[:, 0]) & ix
                        ),
                    )
                )

    save(u, "price")
    alt = events(p, True)
    for label, param in [
        ("events", dict(overrides=alt)),
        ("age120", dict(age=120)),
        ("unlocked", dict(remove_locked=True)),
    ]:
        save(Universe(flow(p, **param), shared=(u.a, u.q)), label)
    for gate in GATES:
        compare(
            q, "gate_" + gate, {k: candidate(u, k, gate=gate) for k in FOCUS}, checks
        )
    # 不只动触发条件，检查涨停、炸板两项市场统计同时去新股。没有逐股事件时用原统计。
    _, z = data()
    upper = z.older_hits
    _, burst = broken(z.index)
    nm = m.copy()
    flag = u.days >= MAIN
    nm.loc[flag, "count"] = upper.loc[MAIN:].to_numpy()
    nm.loc[flag, "broken"] = burst.reindex(u.days[flag], fill_value=0).to_numpy()
    score = mood(nm, 1 - np.mean(u.tape.state(3, 120), axis=1))
    u.prepare("age_breadth", (score >= 70) & (nm["count"].to_numpy() >= 80))
    compare(
        q,
        "count_broken_mature",
        {k: candidate(u, k, gate="age_breadth") for k in FOCUS},
        checks,
    )
    for lag in (1, 2, 3, 5):
        compare(
            q,
            "delay_risk_" + str(lag),
            {k: candidate(u, k, lag=lag) for k in FOCUS},
            checks,
        )
    for key, off in product(CORE, (False, True)):
        # 逐个从情绪分和投票移除，条件型判定保留其他项，避免把坏票当好票。
        used = [k for k in CORE if k != key]
        r = u.tape.state(3, 120, used)
        scores = mood(m, 1 - np.mean(r, axis=1)) if off else u.ratings["strength"]
        n = "drop_test"
        u.prepare(n, (scores >= 70) & (m["count"].to_numpy() >= 80))
        tests = {}
        for k in ("K", "Q", "D"):
            _, cond, keep, w, h, c = TARGETS[k]
            x = u.tape.state(w, h)
            weak = x + 1e-12 >= c / 100
            weak[:, CORE.index(key)] = False
            # 至少三票仍需三票，同一项不能被替代后重复计入。
            if cond == "fail":
                hit = weak[:, 3] & (weak[:, 1] | weak[:, 4])
            else:
                hit = weak.sum(axis=1) >= 3
            hit &= np.isfinite(x[:, [CORE.index(i) for i in used]]).all(axis=1)
            tests[k] = u.make(n, keep=keep, custom=hit)
        compare(
            q,
            ("drop_both_" if off else "drop_risk_") + key,
            tests,
            checks,
            tags=tuple(tests),
        )
    return dict(sources=pd.DataFrame(checks), source_switches=pd.DataFrame(votes))


def local(u):
    """固定情绪门和动作，仅在同一类规则内逐档改变时间和阈值。"""
    rows = []
    h0 = (120, 180, 220, 240, 260, 300)
    c = (60, 65, 68, 69, 70, 71, 72, 75, 80)
    for k in ("K", "Q", "D"):
        gate, name, keep, w, h, level = TARGETS[k]
        w0 = (15, 18, 19, 20, 21, 22, 25) if w == 20 else (5, 8, 9, 10, 11, 12, 15)
        h1 = h0 if h == 240 else (60, 90, 110, 120, 130, 180)
        q0 = c if level == 70 else (70, 75, 78, 79, 80, 81, 82, 85, 90)
        for span, height, cut in product(w0, h1, q0):
            x = u.tape.state(span, height)
            weak = x + 1.0e-12 >= cut / 100
            ok = np.isfinite(x).all(axis=1)
            hit = (
                weak[:, 3] & (weak[:, 1] | weak[:, 4])
                if name == "fail"
                else weak.sum(axis=1) >= 3
            )
            item = u.make(gate, keep=keep, custom=hit & ok)
            for s in (MAIN, G, R):
                a, rule, _ = item[1]
                f = a.run(s, rule)
                lo = np.searchsorted(a.days, s)
                idx = np.flatnonzero(f[:, 10])
                reduced = (hit & ok)[lo + idx - 1].sum()
                rows.append(
                    dict(
                        tag=k,
                        span=span,
                        history=height,
                        cut=cut,
                        start=s,
                        center=span == w and height == h and cut == level,
                        own=bool(f[a.days.searchsorted(20260512) - lo, 10]),
                        reduced=reduced,
                        **brief(item, s),
                    )
                )
    return pd.DataFrame(rows)


def reset(u, q):
    """起点改变时完全重建分支仓位。每月第一个交易日启动计算 12、18、24 个月。"""
    dates = pd.Series(u.days[u.days >= G])
    records = []
    for date in dates.groupby(dates // 100).first():
        start = pd.Timestamp(str(date))
        for length in [12, 18, 24]:
            until = start.replace(day=1) + pd.DateOffset(months=length)
            end = int(until.strftime("%Y%m%d"))
            if end > u.days[-1]:
                continue
            for k in ("v4", "hybrid", S, B, *FOCUS, "W", "split_price"):
                records.append(
                    dict(
                        start=date,
                        end=end,
                        months=length,
                        tag=k,
                        **brief(q[k], date, stop=end),
                    )
                )
    return pd.DataFrame(records)

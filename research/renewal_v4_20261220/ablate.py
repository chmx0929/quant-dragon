"""同一计划只动一个模块。逐日禁用只改当日新开仓的规则，重算所有未来机会和资金历史。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from . import account as e
from . import catalog, inputs
from . import common as c
from . import rules as r
from .inputs import DIRECT, FIRST


def off(p):
    return p.change(left=dict(style=0), right=dict(style=0))


def even(p):
    return p.change(funds=dict(power=0, center=50))


def whole(p):
    return p.change(right=dict(share=0))


def variants(p):
    for x, y, z in product((0, 1), repeat=3):
        a = p if x else off(p)
        if not y:
            a = even(a)
        if not z:
            a = whole(a)
        yield f"rule{x}{y}{z}", a
    for n in range(1, 10):
        # 市场和保护仍保持。只有到期门改为无条件批准快侧多持 n 晚。
        yield (
            f"fixed{n}",
            p.change(
                left=dict(style=1, m=-101, h=-101, extra=n, alt=-1), right=dict(style=0)
            ),
        )
        yield f"limit{n}", p.change(left=dict(extra=n, alt=-1))
    for n in (15, 25, 35, 40, 45):
        yield f"power{n}", p.change(funds=dict(power=n))
    for w in (0, 10, 20, 30, 40, 60):
        yield f"width{w}", p.change(funds=dict(width=w))
    for n in (25, 50, 67, 75, 80):
        yield f"share{n}", p.change(right=dict(share=n))
    for n in range(1, 7):
        yield f"method{n}", p.change(right=dict(method=n))
    for n in (0, 1, 2):
        yield f"scope{n}", p.change(left=dict(scope=n))
    yield "no_slow_ext", p.change(right=dict(style=0))
    yield "no_market", p.change(left=dict(style=1, m=-101))
    yield "no_strength", p.change(left=dict(style=1, h=-101))
    yield "no_step", p.change(left=dict(style=1))
    yield "no_protect", p.change(left=dict(protect=0), right=dict(protect=0))
    yield "no_lift", p.change(left=dict(lift=0), right=dict(lift=0))
    yield "no_guard", p.change(left=dict(trail=0, stop=0), right=dict(trail=0, stop=0))
    yield "old_bid", p.change(left=dict(lead=50, br=20), right=dict(lead=60, br=10))
    yield "same_bid", p.change(left=dict(lead=50, br=50), right=dict(lead=50, br=50))
    yield "old_units", p.change(left=dict(mult=100), right=dict(mult=100))
    yield "old_fund35", p.change(funds=r.C35.funds._asdict())
    yield "old_fund45", p.change(funds=r.C45.funds._asdict())


def single(src, tag, p, b, out):
    # 每个信号日只走过一次。相同信号下两边同时续期时另按钱包拆开看。
    main, y, ba, ll = e.run(src, p, b)
    original = main.gain + 1
    i0 = src.lo(b)
    from .pair import active as at

    default = at(p, src, 0)
    signals = []
    for side in (0, 1):
        x = ll[:, side * 2]
        for sig in np.unique(x[x[:, 32] > 0, 0].astype(int) - 1):
            active = np.flatnonzero((x[:, 0] == sig + 1) & (x[:, 32] > 0))
            this = at(p, src, sig)
            step = this.right if side else this.left
            span = step.life_b if src.t.leg[sig] else step.life
            assert np.array_equal(
                active + i0, np.arange(sig + span, sig + span + len(active))
            )
            signals.append(sig)
            other = (
                this.change(right={"style": 0})
                if side
                else this.change(left={"style": 0})
            )
            counter = c.override(p, src.days[sig], other, src.days[sig + 1])
            stat, alt, v, u = e.run(src, counter, b)
            # 决策前不可能修改已发买单或之前任何一日现金。
            n = active[0]
            np.testing.assert_allclose(
                y.nav.iloc[: n + 1], alt.nav.iloc[: n + 1], atol=1e-12
            )
            np.testing.assert_array_equal(ll[:n], u[:n])
            close = np.flatnonzero(
                (x[:, 0] == sig + 1) & (x[:, 3] <= 0) & (x[:, 2] > 0)
            )
            old = u[:, side * 2]
            earlier = np.flatnonzero(
                (old[:, 0] == sig + 1) & (old[:, 3] <= 0) & (old[:, 2] > 0)
            )
            a1 = x[x[:, 0] == sig + 1, 2].sum() + x[-1, 3] * (x[-1, 0] == sig + 1)
            a2 = old[old[:, 0] == sig + 1, 2].sum() + old[-1, 3] * (
                old[-1, 0] == sig + 1
            )
            cost = x[x[:, 0] == sig + 1, 1].sum()
            info = dict(
                tag=tag,
                start=b,
                wallet=side,
                signal=src.days[sig],
                buy=src.days[sig + 1],
                leg=src.t.leg[sig],
                symbol=src.names[src.t.code[sig]],
                first=src.days[i0 + n],
                base=span,
                nights=len(active),
                strength=x[n, 29],
                market=x[n, 31],
                sell=(src.days[close[-1] + i0] if len(close) else 0),
                otherwise=(src.days[earlier[-1] + i0] if len(earlier) else 0),
                ret=a1 / cost - 1,
                ret0=a2 / cost - 1,
                weight=cost / (y.nav.iloc[sig - i0]),
                log_delta=np.log(original / (stat.gain + 1)),
                gain=main.gain,
                alternative=stat.gain,
                dd=stat.dd,
                win=stat.win,
                changed=int(np.count_nonzero(alt.buys != y.buys)),
            )
            out["renewals"].append(info)
    assert len(signals) == len(set(signals)) or default.right.style
    # 错过的首名并不一定可买，以关闭续持后新出现的实际成交核算。
    stat, g, v, q = e.run(src, c.reprice(p, off), b)
    for label, table in [("actual", ll), ("without", q)]:
        for j in (0, 1):
            a = table[:, j * 2]
            for i in np.flatnonzero(a[:, 1] > 0):
                s = i + i0 - 1
                before = ll[i, j * 2, 1]
                after = q[i, j * 2, 1]
                if before * after > 0:
                    continue
                out["displaced"].append(
                    dict(
                        tag=tag,
                        start=b,
                        wallet=j,
                        side=label,
                        signal=src.days[s],
                        symbol=src.names[src.t.code[s]],
                        amount=a[i, 1],
                        growth=a[a[:, 0] == s + 1, 28].sum(),
                    )
                )
    delta = np.log(original / (stat.gain + 1))
    z = [v for v in out["renewals"] if v["tag"] == tag and v["start"] == b]
    eff = np.array([v["log_delta"] for v in z])
    pos = np.sort(eff[eff > 0])[::-1]
    out["impact"].append(
        dict(
            tag=tag,
            start=b,
            events=len(eff),
            signals=len(set(signals)),
            extended=int(y.extensions.sum()),
            different=len(set(v["nights"] for v in z)),
            plus=len(pos),
            negative=(eff < 0).sum(),
            gain=main.gain,
            off=stat.gain,
            delta=delta,
            sum_alone=eff.sum(),
            interaction=delta - eff.sum(),
            first=pos[:1].sum(),
            two=pos[:2].sum(),
            three=pos[:3].sum(),
        )
    )
    for idx in np.flatnonzero(y.reset):
        s = idx + i0
        n = default.funds.span
        out["allocate"].append(
            dict(
                tag=tag,
                start=b,
                signal=src.days[s],
                symbol=src.names[src.t.code[s]],
                recent=int(np.any(src.t.code[s - min(20, n) : s] >= 0)),
                market=src.feed.m[s, default.funds.market] * 100,
                fast=y.left_w.iloc[idx],
                value=y.nav.iloc[idx],
                freeze=y.reserved.iloc[idx] / y.nav.iloc[idx],
            )
        )
    for j in (0, 1):
        part = ll[:, j * 2]
        for s in np.unique(part[part[:, 1] > 0, 0].astype(int) - 1):
            group = part[:, 0] == s + 1
            dates = np.flatnonzero(group & (part[:, 2] > 0)) + i0
            out["parts"].append(
                dict(
                    tag=tag,
                    start=b,
                    signal=src.days[s],
                    wallet=j,
                    leg=src.t.leg[s],
                    symbol=src.names[src.t.code[s]],
                    buy=src.days[s + 1],
                    cost=part[group, 1].sum(),
                    growth=part[group, 28].sum(),
                    sales=len(dates),
                    separated=len(dates) >= 2,
                    first=src.days[dates[0]] if len(dates) else 0,
                    last=src.days[dates[-1]] if len(dates) else 0,
                    split_qty=part[group, 12].sum(),
                    rest_qty=part[group, 13].sum(),
                    extended=part[group, 32].sum(),
                )
            )


def run(data):
    inputs.check()
    s = c.strict(data)
    out = c.collection()
    for tag, p in catalog.focus().items():
        x = dict(variants(p))
        A = np.array([r.vector(p) for p in x.values()])
        for b in (FIRST, DIRECT):
            single(s, tag, p, b, out)
            for mode in ("matched", "joint_late", "fiveKnown", "hard", "onecent"):
                z = e.many(s, A, b, mode)
                y = pd.DataFrame(z, columns=e.NAMES)
                out["ablate"].append(
                    y.assign(tag=tag, start=b, mode=mode, variant=list(x))
                )
    return c.join(out)

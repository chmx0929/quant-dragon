"""拆开 M1 调拨、M7 到期门和单日预算跳变。只做故障归因，不按新结果重新选参。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import account as a
from . import catalog, inputs, pair, sensitivity
from . import common as c
from .inputs import DIRECT, FIRST


def shifted(src, delta):
    alt = sensitivity.alter(src, delta)

    def inject(cols):
        m = src.feed.m.copy()
        m[:, cols] = alt.feed.m[:, cols]
        return replace(src, feed=src.feed._replace(m=m))

    return {"allocation": inject([1]), "renewal": inject([7]), "together": alt}


def single(src, b, k, plan, bag):
    old, y, _, lots = a.run(src, plan, b)
    for i in np.flatnonzero(y.reset):
        s = i + src.lo(b)
        if s + 1 >= len(src.days):
            continue
        v = pair.active(plan, src, s)
        assert v.funds.market == 1 and v.left.market == 7 and v.funds.span == 20
        fast = y.left_w.iloc[i]
        info = dict(
            tag=k,
            start=b,
            signal=src.days[s],
            symbol=src.names[src.t.code[s]],
            market=100 * src.feed.m[s, 1],
            active=bool(src.feed.hist[s, 19]),
            fast=fast,
            base_gain=old.gain,
        )
        for name, target in (
            ("equal", 50),
            ("swap", int(round(100 - 100 * fast))),
            ("smooth", 0),
        ):
            q = (
                v.change(funds=dict(power=0, center=target))
                if target
                else v.change(funds=dict(power=40, width=20))
            )
            p = c.override(plan, src.days[s], q, src.days[s + 1])
            stat, g, _, changed = a.run(src, p, b)
            # 只调整本金。由于两侧冻结只按可用份额计，任何既有持仓、选股、成交日和数量比例都不应受到影响。
            np.testing.assert_array_equal(y.nav.iloc[: i + 1], g.nav.iloc[: i + 1])
            np.testing.assert_array_equal(g.buys, y.buys)
            np.testing.assert_array_equal(
                lots[:, :, [0, 8, 9, 16, 17, 18, 19, 20, 21]],
                changed[:, :, [0, 8, 9, 16, 17, 18, 19, 20, 21]],
            )
            bag["alone"].append(
                dict(
                    **info,
                    method=name,
                    other=g.left_w.iloc[i],
                    gain=stat.gain,
                    dd=stat.dd,
                    win=stat.win,
                    sharpe=stat.sharpe,
                    benefit=np.log1p(old.gain) - np.log1p(stat.gain),
                )
            )


def run(data):
    inputs.check()
    src = c.strict(data)
    plans = {**pair.read(src), **{k: catalog.read()[k] for k in ("P45", "M40", "M45")}}
    bag = c.collection()
    for b in (FIRST, DIRECT):
        for k, p in plans.items():
            single(src, b, k, p, bag)
            normal, y, _, old_log = a.run(src, p, b)
            for delta in (-10, -5, -2, -1, 0, 1, 2, 5, 10):
                for name, x in shifted(src, delta).items():
                    s, g, _, ll = a.run(x, p, b)
                    if name == "allocation":
                        np.testing.assert_array_equal(
                            old_log[:, :, [0, 8, 9, 16, 17, 18, 19, 20, 21]],
                            ll[:, :, [0, 8, 9, 16, 17, 18, 19, 20, 21]],
                        )
                    redo = (
                        g.reset.eq(1)
                        & y.reset.eq(1)
                        & (abs(g.left_w - y.left_w) > 1.0e-8)
                    )
                    bag["shifts"].append(
                        dict(
                            tag=k,
                            start=b,
                            shift=delta,
                            source=name,
                            reset=redo.sum(),
                            signals=" ".join(str(t) for t in g.index[redo]),
                            buy_days=(g.buys != y.buys).sum(),
                            nights=(g.extensions != y.extensions).sum(),
                            gap=s.gain - normal.gain,
                            **s.to_dict(),
                        )
                    )
                    if delta == 0:
                        np.testing.assert_allclose(s, normal, rtol=0, atol=1.0e-9)
    result = c.join(bag)
    joint = result["shifts"]
    for k, g in joint.groupby(["tag", "start", "shift"]):
        x = g.set_index("source")
        assert x.loc["renewal", "nights"] == x.loc["together", "nights"]
    return result

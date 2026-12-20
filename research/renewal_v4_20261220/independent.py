"""剥离慢侧对当晚新首名的最后一项依赖。以 N45 的退出时钟原样替换，所有其他参数不变。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import catalog, inputs, ledger, pair, performance, storage
from . import common as c
from .inputs import DIRECT, FIRST


def changes(src, raw, b, tag, plan, bag):
    # 仅改变原慢侧持仓的首份开关，不同时换调拨、报价、持有期或快侧评分。
    tests = dict(
        normal={},
        red=dict(method=2),
        fixed6=dict(method=4, first=6, second=6),
        fixed4=dict(method=4),
        weak=dict(method=5),
        whole=dict(share=0),
    )
    for name, v in tests.items():
        q = c.reprice(plan, lambda x: x.change(right=v))
        for mode in ("matched", "late", "joint_late", "hard", "fiveKnown"):
            stat, y, bank, ll = c.simulate(src, tag, q, b, mode)
            line = dict(tag=tag, start=b, variant=name, mode=mode)
            g = c.derive(y)
            bag["summary"].append(performance.note(stat, g, **line))
            if mode != "matched":
                continue
            if name in ("red", "fixed6"):
                bag["account"].append(dict(**line, **c.verify(src, tag, q, raw, b)))
            bag["annual"].extend(ledger.annual(tag, g, start=b, variant=name))
            if name == "normal":
                base = y.copy()
                base_log = ll.copy()
            elif name in ("red", "fixed6"):
                # 对照本次变动引起的单只股票盈亏以及后续是否重新买入。跨日对数贡献之和等于账户变化。
                expected = np.log(y.nav.iloc[-1] / base.nav.iloc[-1])
                acc = 0.0
                for i in np.flatnonzero(
                    (src.days >= b) & (src.t.code >= 0) & (src.days < src.days[-1])
                ):
                    subset0 = base_log[:, :, 0] == i + 1
                    subset = ll[:, :, 0] == i + 1
                    initial = base_log[:, :, 28][subset0].sum()
                    now = ll[:, :, 28][subset].sum()
                    delta = now - initial
                    acc += delta
                    if abs(delta) < 1.0e-10:
                        continue

                    def sold(log):
                        p = np.flatnonzero(
                            ((log[:, :, 0] == i + 1) & (log[:, :, 2] > 0)).any(1)
                        )
                        return " ".join(str(g.index[loc]) for loc in p)

                    bag["change"].append(
                        dict(
                            **line,
                            signal=src.days[i],
                            symbol=src.names[src.t.code[i]],
                            old=initial,
                            new=now,
                            delta=delta,
                            old_days=sold(base_log),
                            new_days=sold(ll),
                        )
                    )
                assert abs(acc - expected) < 1.0e-8
                bag["compare"].append(
                    dict(
                        **line,
                        change=expected,
                        entries=int(np.count_nonzero(base.buys != y.buys)),
                        sales=int(
                            np.count_nonzero(
                                abs(base.release / base.nav - y.release / y.nav)
                                > 1.0e-9
                            )
                        ),
                    )
                )


def run(data, raw):
    inputs.check()
    src = c.strict(data)
    models = {**pair.read(src), **{k: catalog.read()[k] for k in ("M40", "M45", "P45")}}
    out = c.collection()
    for b in (FIRST, DIRECT):
        for k, p in models.items():
            changes(src, raw, b, k, p, out)
    result = c.join(out)
    summaries = result["summary"]
    for phase, keys in (("effects", pair.TAGS), ("ablate", ["M40", "M45", "P45"])):
        other = storage.get(phase, "ablate")
        for k in keys:
            for a, v in (
                ("normal", "rule111"),
                ("red", "method2"),
                ("fixed4", "method4"),
                ("weak", "method5"),
                ("whole", "rule110"),
            ):
                x = summaries[
                    (summaries.tag == k) & (summaries.variant == a)
                ].sort_values(["start", "mode"])
                y = other[(other.tag == k) & (other.variant == v)].sort_values(
                    ["start", "mode"]
                )
                z = x.merge(y, on=["tag", "mode", "start"])
                assert len(z) == 8
                np.testing.assert_allclose(z.gain_x, z.gain_y, rtol=0, atol=1.0e-8)
    # 以原一分钟序列保存大赢家报单价附近实际穿过的时段，避免只凭当天最低价猜测覆盖。
    o = storage.get("confirm", "evidence")
    e = o[
        (o.tag == "GH45")
        & (o["sample"] == "recent")
        & (o.side == "buy")
        & (o.px > 0)
        & (~o.direct)
    ]
    pieces = []
    for (day, symbol, limit), f in e.groupby(["day", "symbol", "quote"]):
        m = raw[f"{symbol}_{day}"]
        times = m[m[:, 3] < limit]
        assert len(times) == f.depth.iloc[0]
        assert times[0, 0] == f.cross.iloc[0]
        pieces.append(
            pd.DataFrame(times, columns="time open high low close".split()).assign(
                day=day, symbol=symbol, quote=limit, orders=len(f)
            )
        )
    result["crossings"] = pd.concat(pieces, ignore_index=True)
    return result

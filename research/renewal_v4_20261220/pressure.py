"""不将拒单、盘口和估价结果放入选股。部分成交在首个可成交日按现实顺序结算。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from research.rotation_v4_20261220 import auctionproof, minuteprice, stress

from . import account, catalog, inputs, integrity
from . import common as c
from .inputs import DIRECT, FIRST


def scenes(data, prices):
    raw = c.raw(data)
    src = c.strict(data)
    # 备选口径不改变市场分和首名；只在撮合时替换开盘证明标志。
    for k in (
        "matched",
        "three",
        "five",
        "eight",
        "fiveKnown",
        "onecent",
        "tick",
        "floor",
        "adverse",
        "late",
        "five_late",
        "joint",
        "joint_late",
        "hard",
        "hard_late",
        "strictOpen",
    ):
        yield k, src, k, None
    yield "legacy", raw, "matched", None
    yield "legacy_direct", raw, "direct", None
    expanded = minuteprice.prepared(src, prices)
    yield "first_minute", expanded, "first_minute", None
    yield "first_equal", expanded, "first_equal", None
    yield "first_only", expanded, "first_only", None
    x = auctionproof.quotes(data)[1]["flat"]
    x.t.bars[: x.lo(DIRECT), :, 12] = 0
    yield "flat", c.raw(x), "matched", None
    # 新账不支持换股时的专属故障码。旧账户仍检验同步单误差。
    for kind, mode, ev in stress.events(src):
        if kind in ("swap_miss", "new_sell", "headlines_direct"):
            continue
        yield kind, src, mode, ev
    for level in (10, 33, 66, 90):
        ev = account.faults(src.t)
        ev[:, 4:6] = level
        yield f"fill_{level}", src, "matched", ev
    for q in (1, 2):
        t = src.t
        ev = account.faults(t)
        ev[:, 10] = q
        yield f"wallet_{q}_late", src, "joint_late", ev


def extra(src, raw):
    """额外要求一定数量的分钟在限价外，不接受刚好触及。区间尾部不计入证明。"""
    for label, lower, upper, count in [
        ("before_1000", 0, 1000, 1),
        ("before_lunch", 0, 1130, 1),
        ("before_close", 0, 1456, 1),
        ("delay5", 935, 1456, 1),
        ("middle5", 935, 1456, 5),
        ("middle10", 935, 1456, 10),
    ]:
        t = src.t
        depth = t.depth.copy()
        depth[:, :, 4:6] = -1
        codes = {s: i for i, s in enumerate(src.names)}
        for key, v in raw.items():
            if v is None:
                continue
            symbol, stamp = key.rsplit("_", 1)
            i = src.lo(int(stamp))
            if (
                i < src.lo()
                or i >= len(t.day)
                or symbol not in codes
                or t.day[i] != int(stamp)
            ):
                continue
            j = codes[symbol]
            clip = v[(v[:, 0] > lower) & (v[:, 0] <= upper) & (v[:, 0] > 925)]
            if len(clip) < count:
                continue
            depth[i, j, 4] = np.partition(clip[:, 3], count - 1)[count - 1]
            depth[i, j, 5] = -np.partition(-clip[:, 2], count - 1)[count - 1]
        x = replace(src, feed=src.feed._replace(t=t._replace(depth=depth)))
        yield label, x, "fiveKnown", None


def run(data, raw, plans=None):
    inputs.check()
    src = c.strict(data)
    if plans is None:
        plans = {**c.base(data), **catalog.read()}
    out = c.collection()
    for iterator in (scenes(data, raw), extra(src, raw)):
        for key, x, mode, ev in iterator:
            scope = (DIRECT,) if key == "strictOpen" else (FIRST, DIRECT)
            for b in scope:
                for tag, p in plans.items():
                    stat, y, _, _ = c.simulate(x, tag, p, b, mode, ev)
                    g = c.derive(y)
                    out["scenes"].append(
                        dict(
                            tag=tag,
                            start=b,
                            scenario=key,
                            still_held=int(g.held.iloc[-1]),
                            **stat.to_dict(),
                        )
                    )
                    if tag not in inputs.OLD and key in (
                        "matched",
                        "half_buy",
                        "half_sell",
                        "fill_25",
                        "every_sell",
                        "joint_late",
                        "first_minute",
                        "onecent",
                        "floor",
                        "adverse",
                        "review",
                        "headlines",
                        "tick",
                        "late",
                    ):
                        if mode in ("onecent",):
                            continue
                        check = c.verify(x, tag, p, raw, b, mode, ev)
                        out["independent"].append(
                            dict(tag=tag, start=b, scenario=key, **check)
                        )
                    if tag not in inputs.OLD and key == "joint_late":
                        out["cut"].append(
                            dict(
                                tag=tag,
                                start=b,
                                scenario=key,
                                **integrity.prefix(x, p, mode, b),
                            )
                        )
    return c.join(out)

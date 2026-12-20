"""同一组日历故障逐日重新记账。所有场景均在评分冻结以后运行。"""

from __future__ import annotations

from .. import account, pressure, rolling, sensitivity
from .. import common as c
from ..inputs import DIRECT, OLD
from . import grid
from . import library as lib


def scenes(data, raw, src):
    yield from pressure.scenes(data, raw)
    yield from pressure.extra(src, raw)
    for amt in (-10, -5, -3, -1, 1, 3, 5, 10):
        yield f"M{amt:+}", sensitivity.alter(src, amt), "matched", None
    for shift in (-2, -1, 1, 2):
        ev = account.faults(src.t)
        ev[:, 2] = shift
        yield f"clock{shift:+}", src, "matched", ev
    for name, mode, pct in (
        ("both50", "matched", 50),
        ("both50_late", "late", 50),
        ("both50_joint", "joint", 50),
        ("both50_hard", "hard", 50),
    ):
        ev = account.faults(src.t)
        ev[:, 4:6] = pct
        yield name, src, mode, ev


def run(data, raw, config):
    src = c.strict(data)
    plans = lib.dictionary(src, config)
    out = c.collection()
    for key, x, mode, ev in scenes(data, raw, src):
        alt = grid.factors(x)
        for b in lib.CUTS:
            if key == "strictOpen" and b != DIRECT:
                continue
            for k, p in plans.items():
                s = alt if k in lib.NEW else x
                info = dict(tag=k, start=b, scenario=key)
                stat, y, *_ = c.simulate(s, k, p, b, mode, ev)
                assert y.cash.min() > -1e-9
                out["scenes"].append(
                    dict(**info, still_held=int(y.held.iloc[-1]), **stat.to_dict())
                )
                if k not in OLD and key in (
                    "both50",
                    "half_buy",
                    "half_sell",
                    "review",
                    "headlines",
                    "late",
                    "floor",
                    "first_minute",
                    "M+3",
                ):
                    out["oracle"].append(
                        dict(**info, **c.verify(s, k, p, raw, b, mode, ev))
                    )
    for b in lib.CUTS:
        for k, s, p in lib.books(src, config):
            rolling.windows(s, k, p, b, out)
    q = c.join(out)
    assert not q["scenes"].duplicated(["tag", "start", "scenario"]).any()
    return q

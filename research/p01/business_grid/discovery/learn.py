"""带有终止上市处置的模型标签。普通开盘成交和基准训练完全一致。"""

import argparse
from unittest.mock import patch
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import actions, labels, machine, panel
from .common import ROOT, init, table
from ..settings import COST, require

DIR = ROOT / "learn_settled"


def actual(p, q, t, j, h, gap):
    enter = t + 1
    end = q.quotes.offers[np.minimum(enter + h, q.quotes.stop), j]
    executed = q.quotes.gap[enter, j] < gap
    mature = np.where(executed, end, np.minimum(enter + h, q.quotes.stop))
    ok = mature < q.quotes.stop
    hit = executed & ok
    ret = np.where(ok, 0.0, np.nan)
    ret[hit] = (
        q.opening[end[hit], j[hit]] / p.aopen[enter[hit], j[hit]] * (1 - COST) - 1
    ) * 100
    require(
        np.isfinite(ret[hit]).all() and (end[hit] >= enter[hit] + 1).all(),
        "结算标签违背日期边界",
    )
    return ret, mature, executed


def compare(a, book, mode, scope):
    p = a.p
    raw = labels.quotes(p)
    out = []
    for x in panel.slices(a, mode, scope, columns=["price", "amount", "mv"]):
        keep = (
            (x.price >= 2.0)
            & (x.amount >= 0.30)
            & (x.mv > 0)
            & p.delisted[a.stop - 1, x.j.to_numpy()]
        )
        t = x.t.to_numpy(int)[keep]
        j = x.j.to_numpy(int)[keep]
        for h in (1, 3, 7):
            before, old, _ = labels.target(p, raw, t, j, h)
            after, new, _ = actual(p, book, t, j, h, 300)
            for i in np.flatnonzero(
                (new != old) | ~np.isclose(before, after, equal_nan=True)
            ):
                require(
                    old[i] >= a.stop and new[i] < a.stop, "未涉及终止上市的标签有变"
                )
                out.append(
                    dict(
                        code=p.codes[j[i]],
                        day=p.days[t[i]],
                        hold=h,
                        settled=p.days[new[i]],
                        result=after[i],
                        kind=book.events[j[i]][1],
                        training=new[i] < p.pos.get("20260105", a.stop) - machine.GAP,
                    )
                )
    vals = pd.DataFrame(
        out, columns=["code", "day", "hold", "settled", "result", "kind", "training"]
    )
    table(DIR / scope / mode / "outcomes.csv", vals)
    print(mode, "actions", len(out), int(vals.training.sum()), flush=True)
    return vals


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--modes",
        nargs="+",
        choices=panel.MODES,
        default=["priority", "agree", "dynamic"],
    )
    cli.add_argument("--pool", default="all")
    cli.add_argument("--threads", type=int, default=3)
    cli.add_argument("--check-only", action="store_true")
    opt = cli.parse_args()
    opt.objectives = tuple(machine.OBJECTIVES)
    opt.years = machine.YEARS
    init()
    a = panel.assets()
    book = actions.settle(a.p)
    for mode in opt.modes:
        compare(a, book, mode, opt.pool)
        if not opt.check_only:
            mod = SimpleNamespace(
                __file__=__file__, quotes=lambda _: book, target=actual
            )
            with (
                patch.object(machine, "labels", mod),
                patch.object(machine, "DIR", DIR),
            ):
                machine.run(a, mode, opt.pool, opt)


if __name__ == "__main__":
    main()

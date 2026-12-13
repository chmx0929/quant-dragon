"""单仓预算比例和分仓实验。昨日现金预留，各仓独立退出，禁止卖出同开盘补买。"""

from __future__ import annotations

from itertools import product
from math import sqrt
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    COST,
    END,
    POOLS,
    PERIODS,
    panel,
    window,
)
from research.concept_roles.rotation.stats import Result
from . import frontier, portfolio, group, study
from .capture import DEST

FOLDER = DEST / "allocation"
TARGET = 0.6
STRATEGIES = {
    "p01": (6.0, float("inf"), 950, 0),
    "entry": (5.5, 9.5, 300, 0),
    "linked": (5.5, 9.5, 300, 19),
    "strict": (6.0, 9.5, 300, 19),
    "loose": (5.0, 9.5, 300, 19),
}


def lists(x, key):
    lo, hi, _, _ = STRATEGIES[key]
    by_day = [[] for _ in x.p.days]
    for i, ((t, j), pct) in enumerate(zip(x.ids, x.pct)):
        if lo < pct <= hi:
            by_day[t].append((i, j))
    return by_day


def run(
    x,
    key,
    choices,
    slots,
    scale,
    left,
    right,
    cost=COST,
    style="flat",
    diversify=False,
    one=False,
):
    """日收盘等份上限。风控版本只影响新单，回撤相对于此前账户收盘峰值。"""
    p = x.p
    bars = x.items[0]
    side = sqrt(1 - cost)
    _, _, gap, sell = STRATEGIES[key]
    positions = {}
    plans = []
    navs = []
    orders = []
    cash = peak = 1.0
    for t in range(left, right):
        entries = sales = missed = delayed = pending = 0
        for j, o in list(positions.items()):
            gone = p.delisted[t, j]
            if not gone and not o["exit_signal"]:
                continue
            if not gone and bars[t, j, 0] <= 0:
                delayed += 1
                continue
            value = 0.0 if gone else o["units"] * side * bars[t, j, 0]
            cash += value
            sales += 1
            o.update(
                exit=str(p.days[t]),
                exit_raw=p.open[t, j],
                exit_factor=p.factor[t, j],
                hold=t - p.pos[o["entry"]],
                net=value / o["spent"] - 1,
                value=value,
                status="归零" if gone else "已平仓",
            )
            del positions[j]
        for o in plans:
            j = o["j"]
            if bars[t, j, 4] >= gap:
                missed += 1
                o["status"] = "未成交"
                continue
            if cash + 1e-9 < o["spent"] or j in positions or len(positions) >= slots:
                raise ValueError("现金、重复或仓位检查失败")
            cash = max(0.0, cash - o["spent"])
            entries += 1
            o.update(
                status="持有",
                entry=str(p.days[t]),
                entry_raw=p.open[t, j],
                entry_factor=p.factor[t, j],
                units=o["spent"] * side / bars[t, j, 1],
            )
            positions[j] = o
        nav = cash
        for j, o in positions.items():
            mark = o["units"] * bars[t, j, 2]
            nav += mark
            o["value"] = mark
            i = o["candidate"]
            if x.cue[i, 0, sell] == t and not o["exit_signal"]:
                o["exit_signal"] = str(p.days[t])
                o["reason"] = int(x.cause[i, 0, sell])
            pending += bool(o["exit_signal"])
        if not np.isfinite(nav) or nav < 0:
            raise ValueError("账户盯市错误")
        peak = max(peak, nav)
        free = slots - len(positions)
        plans = []
        weight = scale
        if style == "draw" and nav < 0.9 * peak:
            weight *= 0.5
        if (
            style == "market"
            and t >= 20
            and p.market[t] < np.mean(p.market[t - 20 : t])
        ):
            weight *= 0.5
        if free and t + 1 < right and cash > 1e-10:
            ticket = min(cash / free, nav * weight / slots)
            seen = set(positions)
            sectors = {o["sector"] for o in positions.values()}
            for i, j in choices[t]:
                if j in seen:
                    continue
                sector = x.rows[i]["sector"]
                if diversify and sector in sectors:
                    continue
                order = dict(
                    candidate=i,
                    j=int(j),
                    code=str(p.codes[j]),
                    signal=str(p.days[t]),
                    entry="",
                    exit_signal="",
                    exit="",
                    entry_raw=None,
                    entry_factor=None,
                    exit_raw=None,
                    exit_factor=None,
                    sector=sector,
                    reason=None,
                    spent=ticket,
                    value=None,
                    units=0.0,
                    net=None,
                    hold=None,
                    status="待开盘",
                    group=x.obs.rel[i, 0],
                )
                plans.append(order)
                orders.append(order)
                sectors.add(sector)
                seen.add(j)
                if one or len(plans) == free:
                    break
            if sum(v["spent"] for v in plans) > cash + 1e-9:
                raise ValueError("超额委托")
        navs.append(
            (
                str(p.days[t]),
                nav,
                cash,
                len(positions),
                len(plans),
                pending,
                entries,
                sales,
                missed,
                delayed,
            )
        )
    df = (
        pd.DataFrame(orders)
        if orders
        else pd.DataFrame(columns=["entry", "exit", "hold", "net"])
    )
    return Result(pd.DataFrame(navs, columns=portfolio.STATES[:-1]), df)


def windows(folder, label, x, key, choices, slots, scale):
    """留存空仓重启的完整账本。只截取连续净值会保留上个窗口的订单。"""
    for stage in ("review", "short"):
        partial = run(x, key, choices, slots, scale, *window(x.p, *PERIODS[stage]))
        partial.save(folder / label / stage)
        yield dict(slice="reset-" + stage, **partial.metrics(label))


def main():
    FOLDER.mkdir(exist_ok=True)
    study.check_lock()
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    rows = []
    yearly = []
    for src in POOLS:
        x = portfolio.setup(p, assets, group.registry(p, src), "standard")
        for key in STRATEGIES:
            if src == "theme" and key in ("p01", "entry"):
                continue
            choices = lists(x, key)
            grid = [
                (n, r, "flat", False, False)
                for n, r in product((1, 2, 3, 5, 10), (0.5, 0.6, 0.7, 0.8, 0.9, 1.0))
            ]
            grid.extend((1, 1.0, s, False, False) for s in ("draw", "market"))
            grid.extend(
                (n, 1.0, "flat", d, o)
                for n, d, o in product((2, 3, 5), (True, False), (True, False))
                if d or o
            )
            for slots, scale, style, diversify, one in grid:
                label = f"{key}-{src}-{slots}-{round(scale * 100)}-{style}-{int(diversify)}-{int(one)}"
                q = run(
                    x,
                    key,
                    choices,
                    slots,
                    scale,
                    *window(p),
                    style=style,
                    diversify=diversify,
                    one=one,
                )
                row = q.metrics(label)
                rows.append(
                    dict(
                        source=src,
                        strategy=key,
                        slots=slots,
                        scale=scale,
                        style=style,
                        one=one,
                        diversify=diversify,
                        **row,
                    )
                )
                if (
                    scale in (1.0, TARGET)
                    and slots in (1, 2, 3, 5)
                    and not one
                    and not diversify
                    and style == "flat"
                ):
                    q.save(FOLDER / label)
                    yearly.extend(q.sliced(label))
                    yearly.extend(windows(FOLDER, label, x, key, choices, slots, scale))
                    extra = run(
                        x, key, choices, slots, scale, *window(p), cost=COST + 0.003
                    )
                    yearly.append(
                        dict(slice="double", **extra.metrics(label, cost=COST + 0.003))
                    )
                    if slots == 1 and scale == 1:
                        old = (
                            portfolio.single(x, (0, 0, 0), *window(p))
                            if key == "p01"
                            else (
                                frontier.one(
                                    frontier.modified(x, STRATEGIES[key][0]),
                                    STRATEGIES[key][-1],
                                )
                            )
                        )
                        if not np.allclose(q.nav.nav, old.nav.nav, rtol=0, atol=1e-10):
                            raise ValueError("独立逐日分仓账户未还原满仓净值")
                        cols = ["code", "signal", "entry", "exit_signal", "exit"]
                        pd.testing.assert_frame_equal(q.orders[cols], old.orders[cols])
            print(key, src, flush=True)
    pd.DataFrame(rows).to_csv(
        FOLDER / "comparison.csv", index=False, encoding="utf-8-sig"
    )
    pd.DataFrame(yearly).to_csv(
        FOLDER / "slices.csv", index=False, encoding="utf-8-sig"
    )


if __name__ == "__main__":
    main()

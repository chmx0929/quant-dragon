"""成交失败和机会错位。每个干预从前一笔现金出发再次走过整个账户，不能扣去赢家就算完。"""

from __future__ import annotations

from itertools import combinations
from math import comb
from time import monotonic

import numpy as np
import pandas as pd

from research.exit_v4_20261220 import source

from . import batch, ledger
from . import engine as e
from . import extension as ex
from . import rules as r
from .inputs import FIRST

CORE = {**r.OLD, **ex.stage()}
KEYS = (
    *r.OLD,
    "R47",
    "R47_serial",
    "D10",
    "D_serial_part",
    "D_extend",
    "D4",
    "D20",
    "D_peak",
)
MODES = (
    "matched",
    "direct",
    "adverse",
    "onecent",
    "floor",
    "tick",
    "three",
    "five",
    "eight",
    "fiveKnown",
    "directFive",
    "direct_late",
    "five_late",
    "joint",
    "late",
    "joint_late",
    "hard",
    "hard_late",
    "onlyOpen",
    "strictOpen",
)
SUBSET = ("matched", "joint", "joint_late")
CUT = "gain dd win n sharpe vol gross worst top1 top3 t6 peak_age switched switch_buys early extended delayed reject".split()


def signals(data):
    return np.flatnonzero(
        (data.t.code >= 0) & (data.days >= FIRST) & (data.days < data.days[-1])
    )


def alerts(data):
    y = source.load()["alerts"]
    table = []
    ids = signals(data)
    assert len(ids) == len(y) == 134
    for i, a in zip(ids, y, strict=True):
        assert (data.days[i], data.days[i + 1], data.names[data.t.code[i]]) == (
            a["day"],
            a["buy"],
            a["symbol"],
        )
        assert all(d <= a["buy"] for d, _, z in a["titles"])
        assert not a["hits"]
        d = {
            k: sum(t == k for _, t, _ in a["titles"])
            for k in ("case", "review", "unlock")
        }
        table.append(
            dict(
                signal=a["day"],
                symbol=a["symbol"],
                buy=a["buy"],
                **d,
                hits=len(a["hits"]),
            )
        )
    return pd.DataFrame(table)


def events(data):
    f = alerts(data)
    ev = e.faults(data.t)
    names = {
        "case": f.case > 0,
        "review": f.case + f.review > 0,
        "unlock": f.unlock > 0,
        "headlines": f.case + f.review + f.unlock > 0,
    }
    for k, mask in names.items():
        x = ev.copy()
        x[data.days.searchsorted(f.buy[mask]), 0] = -1
        yield k, "matched", x
        if k == "headlines":
            assert mask.sum() == 15
            for scenario in ("direct", "joint", "joint_late", "hard", "hard_late"):
                yield k + "_" + scenario, scenario, x
    for kind, col, level in (
        ("swap_miss", 3, 1),
        ("every_sell", 3, 2),
        ("new_sell", 3, 3),
        ("first_slice", 3, 4),
        ("residue", 3, 5),
        ("left_buy", 10, 1),
        ("right_buy", 10, 2),
        ("half_buy", 4, 50),
        ("half_sell", 5, 50),
    ):
        x = ev.copy()
        x[:, col] = level
        yield kind, "matched", x
    for pct in [25, 50, 75]:
        x = ev.copy()
        x[:, 4:6] = pct
        yield f"fill_{pct}", "matched", x
        if pct == 50:
            yield "half_joint", "joint", x


def run_modes(data, plans):
    results = []
    commands = [(k, k, None) for k in MODES] + list(events(data))
    for name, mode, event in commands:
        samples = {k: p for k, p in plans.items() if not isinstance(p, dict)}
        a = batch.frame(data, samples, mode=mode, event=event)
        pieces = [a]
        walks = []
        for tag, p in plans.items():
            if isinstance(p, dict):
                v = e.run(data, p, mode=mode, shock=event)[0]
                walks.append(v.rename(tag))
        if walks:
            pieces.append(pd.DataFrame(walks))
        values = pd.concat(pieces)
        results.append(values.rename_axis("tag").reset_index().assign(mode=name))
    return pd.concat(results, ignore_index=True)


def target_days(data, p):
    s, g, ba, v = e.run(data, p)
    h = ledger.trades(data, g, v)
    assert (h.sell.eq(0).sum() == 0) or len(h[h.sell > 0]) > 5
    ordered = h[(h.sell > 0) & (h.growth > 0)].sort_values("growth", ascending=False)
    return ordered, h, g, ba, v


def omit(data, models, anchors=CORE):
    out = []
    tops = {
        k: target_days(data, v)[0].buy.astype(int).to_list()
        for k, v in {**anchors, **models}.items()
    }
    sets = {
        "old_top3": sorted({d for k in r.OLD for d in tops[k][:3]}),
        "focus_top3": sorted(
            {d for k in (*r.OLD, "D10", "D_serial_part", "R47") for d in tops[k][:3]}
        ),
    }
    signals(data) + 1
    for tag, v in models.items():
        current = tops[tag]
        removals = {
            **sets,
            **{f"top{n}": current[:n] for n in (1, 2, 3, 5, 10)},
            **{f"with_{k}": sorted(set(current[:3] + tops[k][:3])) for k in r.OLD},
        }
        for name, days in removals.items():
            x = e.faults(data.t)
            x[data.days.searchsorted(days), 0] = -1
            result = e.run(data, v, shock=x)[0]
            out.append(
                dict(
                    tag=tag,
                    kind=name,
                    buy=" ".join(map(str, days)),
                    **result[CUT].to_dict(),
                )
            )
    return pd.DataFrame(out)


def single(data, p, tag):
    days = data.days
    ix = signals(data)
    acts = []
    rows = []
    base, g, z, lots = e.run(data, p)
    entered = set(days[np.flatnonzero(g.buys.values) + data.lo()])

    def add(kind, i, s, op):
        acts.append(op)
        rows.append(
            dict(
                tag=tag,
                kind=kind,
                day=days[i],
                signal=days[s],
                symbol=data.names[data.t.code[s]],
                leg=data.t.leg[s],
                filled=int(days[s + 1] in entered),
            )
        )

    for k in ix:
        add("miss", k + 1, k, [k + 1, 0, -1])
        if days[k + 1] in entered:
            for a in [-1, 1]:
                add("life" + str(a), k, k, [k, 2, a])
    for j in np.flatnonzero(g.release > 0):
        i = j + data.lo()
        for s in sorted({int(row[0]) - 1 for row in lots[j] if row[2] > 0}):
            add("sell", i, s, [s, 8, i + 1])
        add("sell_all", i, s, [i, 1, -1])
    for j in np.flatnonzero(g.swap_orders > 0):
        i = j + data.lo()
        add("no_swap", i + 1, i, [i, 7, 1])
        add("no_out", i + 1, i, [i + 1, 1, -1])
    seq = batch.shocks(data, p, acts)
    a = pd.concat([pd.DataFrame(rows), seq[CUT]], axis=1)
    a["delta_log"] = np.log1p(a.gain) - np.log1p(base.gain)
    a["delta_dd"] = a.dd - base.dd
    return a


def skip_combinations(data, tag, model, orders=3):
    """所有候选机会共享取消早晨。包括当时没下单的日期，改变历史后该日可能可买。"""
    ix = signals(data) + 1
    n = comb(len(ix), orders)
    cols = np.fromiter(
        (j for item in combinations(ix, orders) for j in item),
        dtype=np.int32,
        count=orders * n,
    ).reshape(n, orders)
    assert len(cols) == n
    acts = np.zeros((n, orders, 3), np.int32)
    acts[:, :, 0] = cols
    acts[:, :, 2] = -1
    trials = batch.shocks(data, model, acts)
    mini = trials.gain.idxmin()
    worst = trials.dd.idxmax()
    detail = dict(
        tag=tag,
        missed=orders,
        count=n,
        min_gain=trials.gain.min(),
        dd=trials.dd.max(),
        max_gain=trials.gain.max(),
        max_dd_days=" ".join(map(str, data.days[cols[worst]])),
        min_days=" ".join(map(str, data.days[cols[mini]])),
        dd_p95=trials.dd.quantile(0.95),
        gain_p05=trials.gain.quantile(0.05),
        median=trials.gain.median(),
        vol=trials.vol.median(),
        sr_p05=trials.sharpe.quantile(0.05),
    )
    for k in (mini, worst):
        ev = e.faults(data.t)
        ev[cols[k], 0] = -1
        stats = e.run(data, model, shock=ev)[0]
        np.testing.assert_allclose(stats, trials.iloc[k], atol=1e-10)
    return detail, trials[["gain", "win", "dd", "sharpe"]].to_numpy()


def exhaustive(data, plans):
    rows = []
    compare = []
    curves = {}
    then = monotonic()
    for n in (2, 3):
        for tag, model in plans.items():
            stats, values = skip_combinations(data, tag, model, n)
            if tag in r.OLD:
                curves[tag] = values
            rows.append(stats)
            for key, bench in curves.items():
                if key == tag:
                    continue
                spread = values - bench
                ahead = spread > 1e-10
                ahead[:, 2] = spread[:, 2] < -1e-10
                compare.append(
                    dict(
                        tag=tag,
                        against=key,
                        n=n,
                        cases=len(values),
                        gain=ahead[:, 0].mean(),
                        win=ahead[:, 1].mean(),
                        lower=ahead[:, 2].mean(),
                        sharpe=ahead[:, 3].mean(),
                        all=ahead.all(axis=1).mean(),
                        gap_min=spread[:, 0].min(),
                        gap_median=np.median(spread[:, 0]),
                    )
                )
            print(
                n,
                tag,
                round(stats["min_gain"], 3),
                round(stats["dd"], 4),
                round(monotonic() - then, 1),
                flush=True,
            )
        curves.clear()
    return dict(envelope=pd.DataFrame(rows), pairwise=pd.DataFrame(compare))


def triple(data):
    return exhaustive(data, {k: CORE[k] for k in KEYS})

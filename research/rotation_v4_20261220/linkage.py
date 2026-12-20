"""取消一天同步单可能带来原来没有的同步单。递归找到这些日期后穷举允许与禁用状态，并分摊交互项。"""

from __future__ import annotations

from itertools import product
from math import comb

import numpy as np
import pandas as pd

from . import batch, catalog
from . import engine as e

TAGS = ("H10", "H75", "H50", "H20", "H25", "S20", "P20", "D10", "R47", "B100")


def available(data, p):
    # 每次只对本轮真的遇到的同步单分两路，历史已取消的状态一直保留。没有用未来的换入日期下单。
    pending = [(e.faults(data.t), data.lo() - 1)]
    seen = set()
    leaves = 0
    while pending:
        ev, previous = pending.pop()
        stat, g, _, _ = e.run(data, p, shock=ev)
        rows = np.flatnonzero(g.swap_orders.to_numpy()) + data.lo()
        nxt = rows[rows > previous]
        if len(nxt):
            i = int(nxt[0])
            seen.add(i)
            assert len(seen) <= 15
            fault = ev.copy()
            fault[i, 7] = 1
            pending.extend([(ev, i), (fault, i)])
        else:
            leaves += 1
    return np.array(sorted(seen), np.int32), leaves


def inputs(rows):
    n = len(rows)
    allow = (np.arange(2**n)[:, None] >> np.arange(n)) & 1
    actions = np.empty((len(allow), n, 3), np.int32)
    actions[:, :, 0] = rows
    actions[:, :, 1] = 7
    actions[:, :, 2] = 1 - allow
    return actions, allow


def apportion(data, tag, model):
    ids, leaves = available(data, model)
    main = e.run(data, model)
    signal = main[1].index[main[1].swap_orders > 0]
    n = len(ids)
    actions, allow = inputs(ids)
    values = batch.shocks(data, model, actions)
    blocked = e.faults(data.t)
    blocked[:, 3] = 1
    np.testing.assert_allclose(
        values.iloc[0], e.run(data, model, shock=blocked)[0], atol=1e-10
    )
    np.testing.assert_allclose(values.iloc[-1], main[0], atol=1e-10)
    scores = np.log1p(values.gain.to_numpy())
    amount = allow.sum(1)
    rows = []
    for j, i in enumerate(ids):
        x = np.arange(len(scores))[allow[:, j] == 0]
        diff = scores[x + (1 << j)] - scores[x]
        weight = np.array([1.0 / n / comb(n - 1, int(m)) for m in amount[x]])
        assert abs(weight.sum() - 1.0) < 1e-10
        rows.append(
            dict(
                tag=tag,
                signal=data.days[i],
                buy=data.days[i + 1],
                symbol=data.names[data.t.code[i]],
                original=int(data.days[i] in signal),
                permitted=diff[-1],
                alone=diff[0],
                average=weight @ diff,
                high=diff.max(),
                low=diff.min(),
                improve=(diff > 1e-10).sum(),
                worse=(diff < -1e-10).sum(),
                unchanged=(np.abs(diff) <= 1e-10).sum(),
                pairs=len(diff),
            )
        )
    np.testing.assert_allclose(
        sum(a["average"] for a in rows), scores[-1] - scores[0], atol=1e-10
    )
    record = dict(
        tag=tag,
        signal_days=len(signal),
        possible=n,
        paths=leaves,
        masks=len(values),
        gain_off=values.gain.iloc[0],
        gain_on=values.gain.iloc[-1],
        diff=scores[-1] - scores[0],
        min_gain=values.gain.min(),
        max_gain=values.gain.max(),
        max_dd=values.dd.max(),
        lowest_sr=values.sharpe.min(),
    )
    return (
        record,
        rows,
        values.assign(tag=tag, allowed=allow.sum(1), bits=np.arange(len(allow))),
    )


def combined(data, tag, p, when):
    # 固定原同步日清单。新单失败只影响同步单，卖单失败覆盖当天两侧的原持仓，额外出现的其他日期仍照常申报。
    n = len(when)
    assert n <= 7
    f = np.array(list(product(range(4), repeat=n)), np.int32)
    ops = np.zeros((len(f), 2 * n, 3), np.int32)
    ops[:, ::2, 0] = when
    ops[:, ::2, 1] = 7
    ops[:, ::2, 2] = f % 2
    ops[:, 1::2, 0] = when + 1
    ops[:, 1::2, 1] = 1
    ops[:, 1::2, 2] = -(f // 2)
    frame = batch.shocks(data, p, ops)
    rows = []
    for key, cond in dict(
        all=np.ones(len(f), bool),
        miss_sell=(f % 2).sum(1) == 0,
        miss_buy=(f // 2).sum(1) == 0,
        one=((f > 0).sum(1) == 1),
        few=((f > 0).sum(1) <= 2),
    ).items():
        v = frame.loc[cond]
        a = v.gain.idxmin()
        z = v.dd.idxmax()
        rows.append(
            dict(
                tag=tag,
                kind=key,
                days=" ".join(map(str, data.days[when + 1])),
                n=len(v),
                min_gain=v.gain.min(),
                dd=v.dd.max(),
                win=v.win.min(),
                sr=v.sharpe.min(),
                worst_gain="s" + "".join(map(str, f[a])),
                worst_dd="s" + "".join(map(str, f[z])),
                minimum_sr="s" + "".join(map(str, f[v.sharpe.idxmin()])),
            )
        )
    return rows


def run(data):
    models = catalog.from_archive(TAGS)
    summary = []
    effects = []
    out = []
    both = []
    for tag, p in models.items():
        line, rows, df = apportion(data, tag, p)
        summary.append(line)
        effects += rows
        out.append(df)
        if line["signal_days"] <= 7:
            when = np.array([data.lo(x["signal"]) for x in rows if x["original"]])
            both += combined(data, tag, p, when)
    return dict(
        summary=pd.DataFrame(summary),
        dates=pd.DataFrame(effects),
        masks=pd.concat(out, ignore_index=True),
        joint=pd.DataFrame(both),
    )

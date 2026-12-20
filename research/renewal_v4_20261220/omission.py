"""精确枚举信号日漏单及两侧连在一起的交易区间。拒绝在委托当日才生效，关闭以后照常继续。"""

from __future__ import annotations

from itertools import combinations
from math import comb
from time import monotonic

import numpy as np
import pandas as pd

from . import catalog, inputs, storage
from . import common as c
from .inputs import DIRECT, FIRST

FIELDS = ["gain", "dd", "win", "n", "sharpe"]
ANCHORS = ["v4", "KK4", "J", "L35", "L45_U"]
SIZE = 24000


def cards(src, b):
    ids = np.flatnonzero(
        (src.days >= b) & (src.t.code >= 0) & (src.days < src.days[-1])
    )
    assert len(ids) == (134 if b == FIRST else 66)
    assert np.all(src.t.code[ids] >= 0)
    return ids + 1


def rows(cards, num):
    ids = np.fromiter(
        combinations(cards, num),
        dtype=np.dtype((np.int32, (num,))),
        count=comb(len(cards), num),
    )
    actions = np.zeros((len(ids), num, 3), np.int32)
    actions[:, :, 0] = ids
    actions[:, :, 2] = -1
    return actions


def run_all(src, tag, p, event, b):
    table = []
    for low in range(0, len(event), SIZE):
        t = c.shocks(src, tag, p, event[low : low + SIZE], start=b)
        table.append(t[FIELDS].to_numpy())
    return np.vstack(table)


def missing(src, b, policies, bag, degree):
    signals = cards(src, b)
    event = rows(signals, degree)
    cases = event[:, :, 0]
    base = {}
    for tag, p in policies.items():
        key = dict(start=b, tag=tag, degree=degree, cases=len(cases))
        data = run_all(src, tag, p, event, b)
        gain, dd, win, n, sr = data.T
        raw = c.stats(src, tag, p, b)
        assert np.isfinite(data).all()
        changed = abs(gain - raw.gain) > 1e-9
        bag["summary"].append(
            dict(
                **key,
                changed=int(changed.sum()),
                base=raw.gain,
                low=gain.min(),
                q05=np.quantile(gain, 0.05),
                med=np.median(gain),
                mean=gain.mean(),
                maxdd=dd.max(),
                dd95=np.quantile(dd, 0.95),
                low_win=win.min(),
                low_sr=sr.min(),
                negative=(gain <= 0).sum(),
                loss=(np.log1p(raw.gain) - np.log1p(gain)).max(),
            )
        )
        if degree == 1:
            a = cases[:, 0]
            v = pd.DataFrame(data, columns=FIELDS)
            v = v.assign(
                signal=src.days[a - 1],
                buy=src.days[a],
                symbol=src.names[src.t.code[a - 1]],
                impact=np.log1p(raw.gain) - np.log1p(gain),
                **key,
            )
            bag["singles"].append(v)
        for col, j in zip(
            ("low", "maxdd", "low_win", "low_sr"),
            (gain.argmin(), dd.argmax(), win.argmin(), sr.argmin()),
            strict=True,
        ):
            ev = c.model(tag).faults(src.t)
            ev[cases[j], 0] = -1
            proof = c.stats(src, tag, p, b, shock=ev)
            np.testing.assert_allclose(
                proof[FIELDS].to_numpy(), data[j], rtol=0, atol=1e-9
            )
            bag["tail"].append(
                dict(
                    **key,
                    criterion=col,
                    **dict(zip(FIELDS, data[j], strict=True)),
                    days=" ".join(map(str, src.days[cases[j]])),
                    signals=" ".join(map(str, src.days[cases[j] - 1])),
                    symbols=" ".join(src.names[src.t.code[cases[j] - 1]]),
                )
            )
        if tag in ANCHORS:
            base[tag] = data
        if tag not in inputs.OLD:
            for name, x in base.items():
                gap = gain - x[:, 0]
                # 是否改变任一侧要与各自无漏单对比，不能借用第一种故障结果。
                cut = changed | (
                    abs(x[:, 0] - c.stats(src, name, policies[name], b).gain) > 1e-9
                )
                q = gap.argmin()
                bag["relative"].append(
                    dict(
                        **key,
                        baseline=name,
                        above=(gap > 1.0e-9).mean(),
                        changed=cut.sum(),
                        changed_above=(gap[cut] > 1.0e-9).mean(),
                        min_gap=gap.min(),
                        min_log=(np.log1p(gain) - np.log1p(x[:, 0])).min(),
                        above_sr=(sr > x[:, 4]).mean(),
                        below_dd=(dd < x[:, 1]).mean(),
                        highest_dd_diff=(dd - x[:, 1]).max(),
                        at=" ".join(map(str, src.days[cases[q]])),
                        own=gain[q],
                        ref=x[q, 0],
                    )
                )


def cycles(deals):
    out = []
    for s in deals.sort_values("buy").itertuples():
        if not out or s.buy > out[-1][1]:
            out.append([s.buy, s.sell or inputs.END, 1, s.growth])
        else:
            v = out[-1]
            v[1] = max(v[1], s.sell or inputs.END)
            v[2] += 1
            v[3] += s.growth
    return out


def groups(src, b, plans, deals, out):
    x = deals[deals["sample"] == ("recent" if b == DIRECT else "strict")]
    sets = {}
    universe = cards(src, b)

    def add(kind, key, a):
        if len(a) > 0:
            sets[kind, key] = a

    for k, d in x.groupby("tag"):
        if k not in plans:
            continue
        df = d.sort_values("growth", ascending=False)
        for n in (1, 2, 3, 5):
            add("top" + str(n), k, src.days.searchsorted(df.buy.to_numpy()[:n]))
        joined = sorted(cycles(df), key=lambda y: -y[3])
        for n in (1, 2, 3):
            times = [
                universe[(src.days[universe] >= i) & (src.days[universe] <= j)]
                for i, j, _, _ in joined[:n]
            ]
            add("cycles" + str(n), k, np.unique(np.concatenate(times)))
        for i, j, n, growth in joined:
            out["cycles"].append(
                dict(tag=k, start=b, begin=i, end=j, trades=n, log_growth=growth)
            )
    for code in np.unique(src.t.code[universe - 1]):
        add("symbol", src.names[code], universe[src.t.code[universe - 1] == code])
    for span in (5, 10, 20):
        for i in universe:
            add(
                "block" + str(span),
                str(src.days[i]),
                universe[(universe >= i) & (universe < i + span)],
            )
    ev = np.zeros((len(sets), max(map(len, sets.values())), 3), np.int32)
    ev[:, :, 0] = -1
    ev[:, :, 2] = -1
    for i, group in enumerate(sets.values()):
        ev[i, : len(group), 0] = group
    for tag, p in plans.items():
        frame = pd.DataFrame(run_all(src, tag, p, ev, b), columns=FIELDS)
        frame["type"] = [k for k, _ in sets]
        frame["source"] = [str(k) for _, k in sets]
        frame["days"] = [" ".join(map(str, src.days[a])) for a in sets.values()]
        out["groups"].append(frame.assign(start=b, tag=tag))


def run(data):
    inputs.check()
    src = c.strict(data)
    out = c.collection()
    plans = {**c.base(data), **catalog.focus()}
    deals = storage.get("performance", "deals")
    begin = monotonic()
    for b in (DIRECT, FIRST):
        groups(src, b, plans, deals, out)
        for degree in (1, 2, 3):
            missing(src, b, plans, out, degree)
            print("共同漏单", b, degree, round(monotonic() - begin, 1), flush=True)
    return c.join(out)

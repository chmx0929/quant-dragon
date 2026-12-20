"""成交集中度与计入路径替代的压力。冲击永不用于在线择股、预知次日成交或调整报价。"""

from __future__ import annotations

from copy import copy
from itertools import product

import numpy as np
import pandas as pd

from research.auction_v4_20261219.resilience import quick
from research.board_v4_20261220.accounts import brief, daily
from research.board_v4_20261220.joint import simulate

from .accounts import PRINCIPAL
from .designs import MAIN, G, R, V
from .execution import BASES

FIELDS = ("gain", "dd", "win", "w", "n")


def array(f):
    x = quick(f)
    return np.array([x[k] for k in FIELDS])


def stats(data, base, names):
    """两条路径同一冲击，无关的方案保持原状态。"""
    g = (data[:, 0] + 1) / (base[:, 0] + 1) - 1
    d = data[:, 1] - base[:, 1]
    w = data[:, 2] - base[:, 2]
    better = g > 1e-10
    safer = d < -1e-10
    both = better & safer
    return dict(
        cases=len(g),
        better=better.sum(),
        safer=safer.sum(),
        both=both.sum(),
        all3=(both & (w >= -1e-10)).sum(),
        worst=g.min(),
        best=g.max(),
        min_gain=data[:, 0].min(),
        max_dd=data[:, 1].max(),
        worst_dd_diff=d.max(),
        min_win=data[:, 2].min(),
        worst_case=names[g.argmin()],
        best_case=names[g.argmax()],
        poor_gain=names[data[:, 0].argmin()],
        poor_dd=names[data[:, 1].argmax()],
    )


def removals(q):
    """精确枚举一日和两日失败。第二日允许落在首次失败新产生的交易上，按可影响路径的日期计数。"""
    singles = []
    counts = []
    paired = []
    double = []
    for start in (G, R, MAIN):
        days = q[V][0].days
        lo = days.searchsorted(start)
        byday = days[lo:]
        base = {}
        one = {}
        two = {}
        for k in PRINCIPAL:
            item = q[k]
            original = simulate(item, start, ())
            base[k] = array(original)
            two[k] = {}
            for side in (0, 2):
                one[k, side] = {}
                for j in np.flatnonzero(original[:, 10 if side == 0 else 3]):
                    d = int(byday[j])
                    f = simulate(item, start, ((d, side),), original)
                    code = item[0].x.stocks[abs(int(original[j, 13]))]
                    z = array(f)
                    one[k, side][d] = z
                    singles.append(
                        dict(
                            start=start,
                            tag=k,
                            day=d,
                            side=side,
                            code=code,
                            relative=f[-1, 0] / original[-1, 0] - 1,
                            **dict(zip(FIELDS, z)),
                        )
                    )
                    if start == MAIN or side != 0:
                        continue
                    two[k][d] = {}
                    for t in np.flatnonzero(f[:, 10]):
                        if t <= j:
                            continue
                        second = int(byday[t])
                        after = simulate(item, start, ((d, 0), (second, 0)), f)
                        v = array(after)
                        two[k][d][second] = v
                        double.append(
                            dict(
                                tag=k,
                                start=start,
                                first=d,
                                second=second,
                                **dict(zip(FIELDS, v)),
                            )
                        )
        for k, r in product(PRINCIPAL, BASES):
            if k == r:
                continue
            meta = dict(
                start=start,
                tag=k,
                base=r,
                original=(1 + base[k][0]) / (1 + base[r][0]) - 1,
            )
            for side in (0, 2):
                a, b = one[k, side], one[r, side]
                dates = sorted(set(a) | set(b))
                va = np.array([a.get(d, base[k]) for d in dates])
                vb = np.array([b.get(d, base[r]) for d in dates])
                counts.append(
                    dict(**meta, side=side, **stats(va, vb, [str(d) for d in dates]))
                )
            if start == MAIN:
                continue
            pairnames = []
            scores = []
            for d in sorted(set(two[k]) | set(two[r])):
                a = two[k].get(d, one[k, 0])
                b = two[r].get(d, one[r, 0])
                for e in sorted(set(a) | set(b)):
                    if e <= d:
                        continue
                    pairnames.append(str(d) + "|" + str(e))
                    scores.append(
                        [
                            a.get(e, one[k, 0].get(d, base[k])),
                            b.get(e, one[r, 0].get(d, base[r])),
                        ]
                    )
            u, v = np.array(scores).transpose(1, 0, 2)
            paired.append(dict(**meta, **stats(u, v, pairnames)))
    return dict(
        once=pd.DataFrame(singles),
        shared_once=pd.DataFrame(counts),
        shared_pairs=pd.DataFrame(paired),
        double=pd.DataFrame(double),
    )


def stock_rule(item, banned):
    a, (b, rule, k) = item
    alt = copy(b)
    alt.p = b.p.copy()
    sites = np.flatnonzero(alt.p[:, 0])
    for i in sites:
        if b.x.stocks[abs(int(b.p[i, 0]))] in banned:
            alt.p[i, 0] = 0
    return a, (alt, rule, k)


def exclude(item, start, dates):
    shock = np.zeros((len(item[0].days), 3))
    shock[np.isin(item[0].days, list(dates)), 0] = 1.0
    return brief(item, start, shock=shock)


def fixed(f, part, drop):
    """保持原账户的在仓日历和其他每笔百分比不变。归零被扣除交易的所有持仓日和卖出日。"""
    rets = np.diff(np.log(np.r_[1.0, f.nav.to_numpy()]))
    for i in part[part.buy.isin(drop)].itertuples():
        rets[(f.index >= i.buy) & (f.index <= i.sell)] = 0.0
    nav = np.r_[1.0, np.exp(np.cumsum(rets))]
    dd = (1.0 - nav / np.maximum.accumulate(nav)).max()
    kept = part[~part.buy.isin(drop)]
    np.testing.assert_allclose(nav[-1], (1 + kept.account).prod(), rtol=1e-10)
    n = len(kept)
    w = (kept.stock > 1e-11).sum()
    return dict(n=n, w=w, win=w / max(1, n), gain=nav[-1] - 1.0, dd=dd)


def head(q, trades):
    rows = []
    bygroup = []
    summary = []
    basepairs = []
    for start in (G, R, MAIN):
        subs = trades[trades.start == start].copy()
        subs["log"] = np.log1p(subs.account)
        subs["month"] = subs.buy // 100
        subs["quarter"] = subs.buy // 10000 * 10 + (subs.buy // 100 % 100 - 1) // 3 + 1
        subs["year"] = subs.buy // 10000
        for k in PRINCIPAL:
            item = q[k]
            f = daily(item, start)
            part = subs[subs.tag == k].copy()
            assert part.sell.max() <= f.index[-1] and f.held.iat[-1] == 0
            np.testing.assert_allclose(
                np.log(f.nav.iat[-1]), part.log.sum(), atol=1e-11
            )
            pos = part.loc[part.log > 0, "log"]
            for name in ("buy", "code", "month", "quarter", "year"):
                totals = part.groupby(name).log.sum().sort_values(ascending=False)
                positive = totals[totals > 0]
                weights = positive / positive.sum()
                summary.append(
                    dict(
                        tag=k,
                        start=start,
                        level=name,
                        unique=len(totals),
                        positive=len(positive),
                        n_eff=1 / (weights**2).sum(),
                        positive_top3=weights.iloc[:3].sum(),
                        pos_sum=positive.sum(),
                        log=totals.sum(),
                        top=str(totals.index[0]),
                        top1=positive.iat[0] / totals.sum(),
                        top3=positive.iloc[:3].sum() / totals.sum(),
                        top5=positive.iloc[:5].sum() / totals.sum(),
                    )
                )
                if name == "buy":
                    continue
                days = item[0].days
                for key, value in totals.items():
                    if name == "code":
                        test = brief(stock_rule(item, {key}), start)
                    else:
                        calendar = {
                            "month": days // 100,
                            "quarter": days // 10000 * 10
                            + (days // 100 % 100 - 1) // 3
                            + 1,
                            "year": days // 10000,
                        }[name]
                        test = exclude(item, start, days[calendar == key])
                    bygroup.append(
                        dict(
                            tag=k,
                            start=start,
                            level=name,
                            key=str(key),
                            share=value / part.log.sum(),
                            kept_fixed=f.nav.iat[-1] * np.exp(-value) - 1,
                            **{n: test[n] for n in FIELDS},
                        )
                    )
            for src in dict.fromkeys([k, "D2", "W"]):
                ref = subs[subs.tag == src].nlargest(10, "log")
                ref = ref[ref.log > 0]
                for j in (1, 2, 3, 5, 10):
                    top = ref.head(j)
                    if len(top) < j:
                        continue
                    selected = part.buy.isin(top.buy)
                    dates = set(top.buy)
                    contribution = part.loc[selected, "log"].sum()
                    choices = {
                        "fixed": fixed(f, part, dates),
                        "orders": exclude(item, start, dates),
                        "companies": brief(stock_rule(item, set(top.code)), start),
                    }
                    for how, detail in choices.items():
                        rows.append(
                            dict(
                                tag=k,
                                start=start,
                                leader=src,
                                rank=j,
                                remove=how,
                                dates="|".join(map(str, top.buy)),
                                names="|".join(top.name),
                                matched=selected.sum(),
                                share=contribution / part.log.sum(),
                                pos_share=contribution / pos.sum(),
                                **{n: detail[n] for n in FIELDS},
                            )
                        )
    groups = pd.DataFrame(bygroup)
    for (start, name), g in groups.groupby(["start", "level"]):
        values = g.set_index(["tag", "key"])[list(FIELDS)]
        cache = {
            k: np.array([v[n] for n in FIELDS])
            for k, v in ((k, brief(q[k], start)) for k in PRINCIPAL)
        }
        for k, base in product(PRINCIPAL, BASES):
            if k == base:
                continue
            a, b = values.loc[k], values.loc[base]
            ix = sorted(set(a.index) | set(b.index))
            # 无该证券或月份的已成交买单时，取消有关买单不会改变成交、信号或在仓路径。
            x = a.reindex(ix).fillna(dict(zip(FIELDS, cache[k]))).to_numpy(float)
            y = b.reindex(ix).fillna(dict(zip(FIELDS, cache[base]))).to_numpy(float)
            basepairs.append(
                dict(start=start, tag=k, base=base, level=name, **stats(x, y, ix))
            )
    return dict(
        head=pd.DataFrame(rows),
        clusters=groups,
        cluster_pairs=pd.DataFrame(basepairs),
        concentration=pd.DataFrame(summary),
    )

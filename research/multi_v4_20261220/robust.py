"""固定配对分解、过去重选和联合故障。额外两个账户的补充检验，不能充作预留样本。"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd

from .blend import align, combine, detail
from .counterfactual import remove, stress
from .engine import clock
from .metrics import years
from .paired import fast, stress_all
from .rules import REF, STRESS
from .universe import MAIN, G, R

ENTRY = "MixAll+MixSolo"
VALUE = "joint_Protect+MixSolo"
CHECK = (ENTRY, VALUE, "MixDelta+MixSolo", "S+W", "D2+W", "MixAll+W")


def daily(frame):
    return {k: v.set_index("day").sort_index() for k, v in frame.groupby("tag")}


def components(q):
    # 严格分离当时可取的参数和按全样本回看选出的规则。
    sr = q["RollTrainS"]
    kr = q["RollTrainK"]
    assert min(sr) == min(kr) == G
    return {
        **q,
        "rawS": REF["S"],
        "rawK": q["MixSolo"]._replace(weight=3),
        "plainSide": q["MixAll"]._replace(weight=1),
        "frozenS": sr[G],
        "frozenK": kr[G],
    }


def cuts(a, q):
    b = components(q)
    pairs = (
        ("MixAll", "MixSolo"),
        ("Base_MixAll", "MixSolo"),
        ("plainSide", "MixSolo"),
        ("MixAll", "rawK"),
        ("plainSide", "rawK"),
        ("rawS", "rawK"),
        ("rawS", "MixSolo"),
        ("Base_joint_Protect", "MixSolo"),
        ("joint_Protect", "MixSolo"),
        ("MixDelta", "MixSolo"),
        ("Base_MixDelta", "MixSolo"),
        ("RollTrainS", "RollTrainK"),
        ("frozenS", "frozenK"),
    )
    rows = []
    ledger = []
    trades = []
    proof = []
    for start in (G, MAIN, R, 20170101):
        for m, mode in enumerate(STRESS):
            cache = {}
            for left, right in pairs:
                if start < G and left in ("RollTrainS", "frozenS"):
                    continue
                tag = left + "+" + right
                x, y, clashes = align(a, b, left, right, start, mode, cache=cache)
                d, z, p = combine(x, y, 0.5, True)
                rows.extend(
                    dict(tag=tag, origin=start, mode=mode, stops=clashes, **data)
                    for data in years(d)
                )
                # 同一对参数同时通过两套独立成交机，连同两套资金复位计算。
                fast_result = fast(
                    a.tape,
                    *clock(a.tape, b[left]),
                    *clock(a.tape, b[right]),
                    a.tape.day.searchsorted(start),
                    len(a.tape.day),
                    m,
                    np.zeros((len(a.tape.day), 2), np.int8),
                )
                np.testing.assert_allclose(
                    [
                        rows[-len(set(d.index // 10000)) - 1][k]
                        for k in ("gain", "dd", "vol", "sharpe", "mean_gross")
                    ],
                    fast_result,
                    atol=1.0e-9,
                    rtol=1.0e-9,
                )
                if start == G and mode == "matched":
                    ledger.append(
                        d[
                            [
                                "nav",
                                "cash",
                                "held",
                                "orders",
                                "bought",
                                "sold",
                                "won",
                                "dd",
                            ]
                        ]
                        .reset_index()
                        .assign(tag=tag)
                    )
                    proof.append(dict(tag=tag, **detail(a, x, y, d, p)))
                    trades.append(z.assign(tag=tag))
    return dict(
        cuts=pd.DataFrame(rows),
        cut_ledger=pd.concat(ledger, ignore_index=True),
        cut_orders=pd.concat(trades, ignore_index=True),
        cut_intraday=pd.DataFrame(proof),
    )


def failures(a, q):
    t = a.tape
    b = components(q)
    lo = t.day.searchsorted(G)
    date = t.day
    s = np.flatnonzero((date >= G) & (t.code >= 0))
    dates = s[s + 1 < len(t.day)] + 1
    duos = np.array(list(combinations(dates, 2)), np.int32)
    values = []
    impact = []
    common = []
    paired = []
    concentration = []
    for tag in (*CHECK, "RollTrainS+RollTrainK", "frozenS+frozenK"):
        left, right = tag.split("+")
        x, y, _ = align(a, b, left, right, G, "matched")
        g, z, weights = combine(x, y, 0.5, True)
        entries = []
        # 当日总收益按每笔的每日金额增量分摊，合并同股同日的份额。持股期间不复位。
        for p, u in zip((x, y), weights, strict=True):
            m = p.marks.copy()
            previous = g.nav.shift(fill_value=1.0)
            rr = g.nav / previous - 1
            ratios = np.ones(len(g))
            np.divide(np.log1p(rr), rr, out=ratios, where=np.abs(rr) > 1.0e-14)
            j = g.index.searchsorted(m.day)
            m["log"] = u[j] * m.pnl.to_numpy() * ratios[j] / previous.to_numpy()[j]
            m["buy_day"] = date[date.searchsorted(m.signal) + 1]
            entries.append(m)
        v = pd.concat(entries, ignore_index=True)
        v = v.groupby(["buy_day", "symbol"])["log"].sum().rename("log").reset_index()
        z = z.merge(
            v, left_on=["buy", "symbol"], right_on=["buy_day", "symbol"], validate="1:1"
        )
        assert abs(z["log"].sum() - np.log(g.nav.iloc[-1])) < 1.0e-10
        concentration.append(z.assign(tag=tag, fraction=z["log"] / z["log"].sum()))
        for n in (1, 2, 3, 5):
            top = z.nlargest(n, "log")
            for by in ("dates", "stock"):
                when = top.buy.to_list()
                if by == "stock":
                    stock = a.names.searchsorted(top.symbol)
                    block = np.isin(t.code[:-1], stock)
                    when = t.day[1:][block].tolist()
                p1, p2, _ = align(a, b, left, right, G, "matched", remove(t, when))
                after = combine(p1, p2, 0.5, True)[0]
                impact.append(
                    dict(
                        tag=tag,
                        top=n,
                        rule=by,
                        names="|".join(top.name),
                        share=top["log"].sum() / np.log(g.nav.iloc[-1]),
                        **years(after)[0],
                    )
                )
    for case in ("buy", "sell", "pairs"):
        n = (
            len(dates)
            if case == "buy"
            else len(duos)
            if case == "pairs"
            else len(t.day) - lo - 1
        )
        h = np.zeros((n, len(t.day), 2), np.int8)
        ids = np.arange(n)
        if case == "pairs":
            h[ids[:, None], duos, 0] = -1
        elif case == "sell":
            h[ids, lo + 1 + ids, 1] = -1
        else:
            h[ids, dates, 0] = -1
        main = {
            k: stress(t, q[k], h)[:, [1, 2, 5, 6]]
            for k in ("v4", "S", "D2", "W", "A", "Safety")
        }
        for tag in (*CHECK, "RollTrainS+RollTrainK", "frozenS+frozenK"):
            left, right = tag.split("+")
            x = stress_all(
                t, *clock(t, b[left]), *clock(t, b[right]), lo, len(t.day), 0, h
            )
            u = np.argmin(x[:, 0])
            m = np.argmax(x[:, 1])

            def days(i):
                if case == "pairs":
                    return "|".join(str(v) for v in date[duos[i]])
                return str(date[lo + 1 + i if case == "sell" else dates[i]])

            values.append(
                dict(
                    tag=tag,
                    case=case,
                    n=n,
                    low=x[u, 0],
                    worst_days=days(u),
                    high_dd=x[m, 1],
                    dd_days=days(m),
                    p05=np.quantile(x[:, 0], 0.05),
                    med=np.median(x[:, 0]),
                    min_sr=x[:, 3].min(),
                )
            )
            if case != "pairs":
                paired.append(
                    pd.DataFrame(
                        x, columns=["gain", "dd", "vol", "sharpe", "gross"]
                    ).assign(
                        tag=tag,
                        scene=case,
                        day=date[lo + 1 :] if case == "sell" else date[dates],
                    )
                )
            for key, y in main.items():
                plus = x[:, 0] > y[:, 0] + 1.0e-10
                less = x[:, 1] < y[:, 1] - 1.0e-10
                risk = x[:, 3] > y[:, 3] + 1.0e-10
                common.append(
                    dict(
                        tag=tag,
                        base=key,
                        case=case,
                        n=n,
                        gain=plus.sum(),
                        dd=less.sum(),
                        sharpe=risk.sum(),
                        all_three=(plus & less & risk).sum(),
                        worst_advantage=(x[:, 0] - y[:, 0]).min(),
                    )
                )
    return dict(
        duo_calendar=pd.DataFrame(values),
        duo_drop=pd.DataFrame(impact),
        duo_joint=pd.DataFrame(common),
        duo_once=pd.concat(paired, ignore_index=True),
        duo_contribution=pd.concat(concentration, ignore_index=True),
    )

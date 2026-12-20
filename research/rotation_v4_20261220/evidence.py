"""逐张委托、逐笔收入、资金上限、日内路径与实际发生的续持统计。"""

from __future__ import annotations

from collections import defaultdict
from time import monotonic

import numpy as np
import pandas as pd

from . import catalog, ledger, oracle, stress


def activity(g, r):
    orders = r["orders"]
    buys = orders[orders.action == "buy"]
    sales = orders[orders.action == "sell"]
    plans = r["plans"]
    marks = r["marks"]
    triggers = r["triggers"]
    states = r["states"]
    real = g[g.swap_orders > 0]
    dates = plans[plans.why == "together"].day
    assert set(real.index) == set(dates)
    assert sales.loc[sales.px > 0, "age"].min() >= 2
    assert (buys.age == 1).all()
    ok = orders.px > 0
    open_ = orders.opening & ok
    same_day = orders.groupby(["day", "wallet"]).action.nunique()
    both = orders[ok].groupby(["day", "wallet"]).action.nunique()
    by = marks.groupby(["signal", "wallet"])
    seen = by.release.agg(lambda s: (s > 0).sum())
    completed = r["deals"].query("sell>0")
    aged = triggers[triggers.leg == 0]
    weight = aged.entry_weight * aged.fraction
    follows = states.loc[states.extended > 0, ["wallet", "signal"]].drop_duplicates()
    return dict(
        buy=len(buys),
        bought=(buys.px > 0).sum(),
        entry_days=buys[buys.px > 0].day.nunique(),
        split=(seen >= 2).sum(),
        both_plans=(same_day > 1).sum(),
        both_filled=(both > 1).sum(),
        swap_dates=dates.nunique(),
        swaps=buys[buys.why == "swap"].day.nunique(),
        filled_swaps=buys[(buys.why == "swap") & (buys.px > 0)].day.nunique(),
        active_days=(g.held > 0).sum(),
        windows=g.held.max(),
        sales=len(sales),
        unfilled=(sales.px == 0).sum(),
        early=(triggers.why.isin(["weak", "replace"])).sum(),
        replace_dates=triggers.loc[triggers.why.eq("replace"), "day"].nunique(),
        protect=triggers.loc[triggers.why.eq("protect"), ["signal", "wallet", "day"]]
        .drop_duplicates()
        .shape[0],
        extensions=states.extended.sum(),
        renewed=len(follows),
        total_fills=ok.sum(),
        direct=orders.direct.sum(),
        proxy=(open_ & ~orders.direct).sum(),
        nonopening=(ok & ~open_).sum(),
        missing=(ok & (orders.depth < 0)).sum(),
        floor_sales=((sales.px == 0) & (sales.high == sales.floor)).sum(),
        t6=weight[aged.age == 6].sum() / weight.sum(),
        mean_age=completed.age.mean(),
        max_age=completed.age.max(),
        peak_reservation=(g.locked / g.nav).max(),
        max_tied=(g.gross + g.locked / g.nav).max(),
    )


def swaps(data, g, res):
    out = []
    offers = res["plans"]
    orders = res["orders"]
    states = res["states"]
    marks = res["marks"]
    trig = res["triggers"]
    for x in offers[offers.why == "together"].itertuples():
        day = x.day
        j = x.wallet
        old = x.source
        dest = orders[
            (orders.wallet == j) & orders.signal.eq(day) & orders.action.eq("buy")
        ]
        assert len(dest) == 1
        dest = dest.iloc[0]
        d = dest.day
        link = states[
            (states.wallet == j) & states.signal.eq(old) & states.day.eq(day)
        ].iloc[0]
        disposal = orders[
            (orders.wallet == j)
            & orders.signal.eq(old)
            & orders.action.eq("sell")
            & orders.day.eq(d)
        ]
        made = trig[(trig.wallet == j) & trig.signal.eq(old) & trig.day.eq(day)]
        residual = marks[(marks.wallet == j) & marks.signal.eq(old) & marks.day.eq(d)]
        assert (disposal.decided <= day).all()
        entries = marks[(marks.wallet == j) & marks.signal.eq(day)]
        assert (len(entries) > 0) == (dest.px > 0)
        duplicate = marks[(marks.wallet != j) & marks.signal.eq(day)]
        assert x.freeze <= x.cash + 1e-10
        day_nav = g.loc[day, "nav"]
        out.append(
            dict(
                signal=day,
                wallet=j,
                day=d,
                held=old,
                old_symbol=link.symbol,
                new_symbol=x.symbol,
                age=link.age,
                strength=link.strength,
                quality=link.quality,
                market=link.market,
                reason="+".join(sorted(set(made.why))) or "pending"
                if len(disposal)
                else "cash",
                fraction=made.fraction.sum(),
                old_offer=len(disposal),
                old_filled=(disposal.px > 0).sum(),
                old_carry=residual.value.sum() / day_nav,
                quote=dest.quote,
                price=dest.px,
                other=int(len(duplicate) > 0),
                opening=dest.opening,
                direct=dest.direct,
                depth=dest.depth,
                money=x.cash / day_nav,
                pre=x.value / day_nav,
                freeze=x.freeze / day_nav,
                weight=entries.used.sum() / day_nav,
                new_growth=entries.growth.sum(),
                other_growth=duplicate.growth.sum(),
                prior_growth=marks[
                    (marks.wallet == j) & marks.signal.eq(old)
                ].growth.sum(),
            )
        )
    return pd.DataFrame(out)


def by_age(results):
    z = results["triggers"].copy()
    z["amount"] = z.entry_weight * z.fraction
    a = z.groupby(["leg", "age"], as_index=False).agg(
        cost=("amount", "sum"), count=("part", "size"), dates=("day", "nunique")
    )
    a["fraction"] = a.cost / a.groupby("leg").cost.transform("sum")
    return a


def run(data, raw):
    start = monotonic()
    plans = catalog.from_archive(catalog.DEEP)
    tables = defaultdict(list)
    proof = []
    check = []
    intraday = []
    for mode in ("matched", "joint_late"):
        for k, p in plans.items():
            stat, g, results = ledger.details(data, p, raw, mode=mode)
            info = activity(g, results)
            np.testing.assert_allclose(
                [info["t6"], info["extensions"]], [stat.t6, stat.extended], atol=1e-9
            )
            proof.append(dict(tag=k, mode=mode, **info))
            check.append(
                dict(tag=k, mode=mode, **oracle.verify(data, p, raw, mode=mode))
            )
            if mode == "matched" or k in catalog.FOCUS:
                intraday.append(
                    dict(tag=k, mode=mode, **ledger.intraday(data, raw, g, results))
                )
            if mode == "matched" or k in catalog.FOCUS:
                results["age_profile"] = by_age(results)
                results["switches"] = swaps(data, g, results)
                for name, v in results.items():
                    if len(v):
                        v.insert(0, "mode", mode)
                        v.insert(0, "tag", k)
                        tables[name].append(v)
        print(mode, len(plans), round(monotonic() - start, 1), flush=True)
    res = {k: pd.concat(v, ignore_index=True) for k, v in tables.items()}
    return {
        **res,
        "activity": pd.DataFrame(proof),
        "independent": pd.DataFrame(check),
        "intraday": pd.DataFrame(intraday),
        "headline": stress.alerts(data),
    }

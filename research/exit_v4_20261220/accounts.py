"""参考账独立重算与新账户的同口径合账。已归档的年度表只用于核对。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import pandas as pd

from research.duo_v4_20261220 import (
    annual,
    catalog,
    defense,
    reports,
    traces,
)
from research.duo_v4_20261220 import (
    rotation as rt,
)
from research.duo_v4_20261220 import (
    rotation_report as rr,
)
from research.duo_v4_20261220 import (
    suite as old,
)
from research.multi_v4_20261220 import metrics, universe
from research.multi_v4_20261220.rules import SCENES

from . import audit
from . import design as d
from . import engine as e
from . import policy as po

START = d.b.G
RECENT = d.b.R
MAIN = d.b.MAIN
EARLY = 20110101


@dataclass
class Env:
    t: universe.Tape
    a: universe.Source
    f: pd.DataFrame
    q: dict
    opts: dict

    @cached_property
    def tr(self):
        return d.atr(self.t)

    @cached_property
    def policy(self):
        return {**po.BASE, **po.catalog_all()}

    @cached_property
    def prior(self):
        return rr.define(
            {k: old.table(k, "rotation") for k in ("rot_choices", "freq_picks")},
            self.a,
            self.f,
        )

    def old(self, tag, start=START, mode="matched", ev=None):
        if ev is not None:
            assert not isinstance(ev, tuple)
            ev = np.ascontiguousarray(ev[:, :2])
        if tag in d.OLD[-2:]:
            methods, f = self.prior
            return rt.view(self.a, f, self.opts, methods[tag], start, mode, ev)[0]
        return reports.view(self.a, self.q, self.opts, tag, start, mode, ev)[0]

    def pair(self, tag, origin=START, mode="matched", ev=None, **kwargs):
        rule = self.policy[tag] if isinstance(tag, str) else tag
        return e.view(self.t, rule, origin, mode, ev, tr=self.tr, **kwargs)

    def view(self, tag, origin=START, mode="matched", ev=None):
        if isinstance(tag, str) and tag in d.OLD:
            return self.old(tag, origin, mode, ev)
        return self.pair(tag, origin, mode, ev)[0]

    def inspect(self, tag, origin=START, mode="matched", ev=None):
        r = self.policy[tag] if isinstance(tag, str) else tag
        v = self.pair(r, origin, mode, ev)
        return v[0], audit.validate(self, r, origin, mode, ev, v)


def prior_ledger(env, name, g):
    proof = traces.proof(
        env.a, catalog.parts(name, env.q, env.opts), START, "matched", {}
    )
    r = traces.merge(proof, g, env.opts.get(name))
    y = r["orders"]
    orders = y.rename(columns={"arm": "wallet", "proven": "support", "reason": "why"})
    orders["action"] = np.where(y.side == 0, "buy", "sell")
    orders["part"] = np.where(y.side == 0, -1, 2)
    orders["ratio"] = 1.0
    lots = r["parts"]
    path = r["marks"]
    lots = lots.assign(
        first=lots.sell,
        wallet=lots.arm,
        ret=lots.stock,
        parts=(lots.sell > 0).astype(int),
        age=lots.duration,
    )
    lots["trigger6"] = (
        g.index.searchsorted(lots.trigger.fillna(0)) - g.index.searchsorted(lots.signal)
        == 6
    ).astype(float)
    lots["sale6"] = (lots.age == 6).astype(float)
    lots["cost"] = lots.money
    dates = r["deals"].set_index("signal")
    marks = path.assign(
        wallet=path.arm,
        change=path.pnl,
        carried=path.start_value,
        value=path.end_value,
        quantity=path.units,
        remaining=(~path.sell).astype(int),
        growth=path.contribution,
        used=(-path.cashflow).clip(lower=0),
        release=path.cashflow.clip(lower=0),
        buy=path.signal.map(dates.buy),
        leg=path.signal.map(dates.leg),
    )
    marks["age"] = g.index.searchsorted(marks.day) - g.index.searchsorted(marks.signal)
    marks["cost"] = marks.groupby(["wallet", "signal"]).used.transform("sum")
    deal = r["deals"].rename(
        columns={
            "log": "growth",
            "return": "ret",
            "pnl": "gain",
            "arms": "pieces",
            "first_exit": "first",
        }
    )
    deal["fraction"] = deal.cost / g.nav.shift(fill_value=1.0).loc[deal.buy].to_numpy()
    deal["n_sales"] = (
        deal.buy.map(marks[marks.release > 0].groupby("buy").day.nunique())
        .fillna(0)
        .astype(int)
    )
    deal["age"] = deal.buy.map(marks.groupby("buy").age.max())
    deal["win"] = np.where(deal.sell > 0, (deal.ret > 1.0e-11).astype(int), -1)
    assert np.isclose(marks.growth.sum(), np.log(g.nav.iloc[-1]))
    return dict(orders=orders, parts=lots, marks=marks, deals=deal)


def replicate(env, source):
    rows = []
    paths = {}
    reserved = reports.DAILY
    for (tag, origin, mode), group in source.groupby(["tag", "origin", "mode"]):
        g = env.old(tag, origin, mode)
        if origin == START and mode == "matched":
            paths[tag] = g
        error = 0.0
        if tag in po.BASE:
            u = env.pair(tag, origin, mode)[0]
            np.testing.assert_allclose(
                u[reserved], g[reserved], atol=1.0e-9, rtol=1.0e-10
            )
            error = float((g[reserved] - u[reserved]).abs().max().max())
        cur = pd.DataFrame(metrics.years(g)).set_index("year")
        past = group.set_index("year").loc[cur.index]
        keep = "first last n w win gain cumulative dd sharpe vol mean_gross".split()
        np.testing.assert_allclose(
            cur[keep], past[keep], atol=1.0e-9, rtol=1.0e-10, equal_nan=True
        )
        rows.append(
            dict(
                tag=tag,
                origin=origin,
                mode=mode,
                years=len(cur),
                annual_error=(cur[keep] - past[keep]).abs().max().max(),
                daily_error=error if tag in po.BASE else np.nan,
            )
        )
    return paths, pd.DataFrame(rows)


def years(tag, g, origin, mode):
    return [dict(tag=tag, origin=origin, mode=mode, **row) for row in metrics.years(g)]


def daily(g, tag):
    return g.reset_index()[["day", *reports.DAILY]].assign(tag=tag)


def risk(g, verify=False):
    """全段波动只作刻度。另在实际收盘空仓时，按最近 242 日收益分配一笔不加杠杆的现金储备。"""
    from research.multi_v4_20261220 import reserve

    daily = g.nav / g.nav.shift(fill_value=1.0) - 1.0
    vol = daily.std(ddof=1) * np.sqrt(242)
    scale = 0.15 / vol
    normalized = np.cumprod(1.0 + scale * daily.to_numpy())
    out = [
        dict(risk="raw", scale=1.0, **reserve.metrics(g.nav.to_numpy())),
        dict(risk="same15", scale=scale, **reserve.metrics(normalized)),
    ]
    for target in (0.12, 0.15, 0.18):
        estimate = reserve.intervals(g, target, 242)
        if verify:
            np.testing.assert_allclose(
                estimate, reserve.streaming(g, target, 242), atol=1.0e-9, rtol=1.0e-10
            )
        out.append(
            dict(
                risk=str(round(100 * target)) + "_242",
                scale=(1 - estimate[:, 2] / estimate[:, 0]).mean(),
                **reserve.metrics(estimate[:, 0]),
            )
        )
    return out


def compact(env, tag, g):
    row = metrics.measure(g)
    row.update(
        top3=np.nan,
        mean_reserved=g.reserved.mean(),
        turnover=(g.used / g.nav.shift(fill_value=1)).sum() / (len(g) / 242),
        log_per_exposure=np.log1p(row["gain"]) * 242 / len(g) / row["mean_gross"],
    )
    return row


def diagnostics(tag, g, info):
    y = info["deals"]
    parts = info["parts"]
    legs = parts[(parts.leg == 0) & (parts.sell > 0)]
    total = y.growth.sum()
    assert abs(total - np.log(g.nav.iloc[-1])) < 1.0e-9
    leaders = legs.cost.sum()
    volume = legs.cost / g.nav.shift(fill_value=1.0).loc[legs.buy].to_numpy()

    # 按各笔买入日账户净值归一的成本加权，避免后期净值放大高估后期份额。
    def share(name):
        return np.average(legs[name], weights=volume) if leaders else 0.0

    r = compact(None, tag, g)
    r.update(
        tag=tag,
        log=total,
        top1=y.growth.max() / total,
        top3=y.growth.nlargest(3).sum() / total,
        top5=y.growth.nlargest(5).sum() / total,
        weakest=y.growth.min(),
        left_only=int((y.side == 0).sum()),
        right_only=int((y.side == 1).sum()),
        shared=int((y.pieces == 2).sum()),
        leaders=int((y.leg == 0).sum()),
        leader_parts=len(legs),
        multi_exit=int((y.n_sales > 1).sum()),
        part_exit=int((parts.parts > 1).sum()),
        trigger6=share("trigger6"),
        sale6=share("sale6"),
        trigger6_n=int((legs.trigger6 > 0).sum()),
        sale6_n=int((legs.sale6 > 0).sum()),
        leader_growth=y[y.leg == 0].growth.sum(),
        break_growth=y[y.leg == 1].growth.sum(),
    )
    return r


def early_env():
    a, f = d.b.rebuild(True)
    t, data, q, opts = d.prepare(a, f)
    return Env(t, data, f, q, opts)


def frames():
    return dict(
        orders="wallet day signal leg symbol action part ratio age decided due why trigger_age bp quote px ref open high low upper floor depth opening direct support fail",
        deals="signal buy symbol leg pieces side cost growth gain ret sell age n_sales fraction first win",
        parts="wallet signal symbol leg buy sell age cost entry ret parts first trigger6 sale6 timed variable",
        marks="day wallet buy signal symbol leg change used release value remaining cost age carried quantity basis growth",
    )


def subset(key, x):
    if key not in frames():
        return x
    return x.reindex(columns=frames()[key].split())


def save_part(group, detail, tag, env):
    from research.multi_v4_20261220.audit import name_at, names

    for k, x in detail.items():
        if k == "deals":
            rows = subset(k, x)
            rows["name"] = [
                name_at(names(), row.symbol, int(row.signal))
                for row in rows.itertuples()
            ]
        else:
            rows = subset(k, x)
        group[k].append(rows.assign(tag=tag))


def year_set(env, tag, start, mode, proof=False):
    g = env.view(tag, start, mode)
    if proof:
        return (
            g,
            years(tag, g, start, mode),
            [
                dict(tag=tag, origin=start, mode=mode, **r)
                for r in risk(g, start == START)
            ],
        )
    return g, years(tag, g, start, mode), []


def basics():
    return [
        *d.OLD,
        *[
            f"{stage}_{family}_{what}"
            for stage, kind in (
                ("M", "main all whole"),
                ("X", "main one6 whole both top"),
                ("C", "main whole dual main_low"),
            )
            for family in d.FAMILY
            for what in kind.split()
        ],
        *[f"Walk_{stage}_{family}_main" for stage in po.PICK for family in d.FAMILY],
    ]


def run(env):
    np.testing.assert_array_equal(defense.flags(env.a)["H60"], env.a.meta.S_cut)
    old_rows = annual.gather()
    old_rows = old_rows[old_rows.tag.isin(d.OLD)]
    paths, diff = replicate(env, old_rows[old_rows.origin != EARLY])
    assert set(paths) == set(d.OLD)
    print("七套基准", len(diff), "组，原始对照通过", flush=True)
    modes, curves, measured, summary, compared, plans = [], [], [], [], [], []
    details = defaultdict(list)
    old = early_env()
    np.testing.assert_array_equal(defense.flags(old.a, True)["H60"], old.a.meta.S_cut)
    _, errors = replicate(old, old_rows[old_rows.origin == EARLY])
    diff = pd.concat([diff, errors], ignore_index=True)
    focus = set(basics())
    book = env.policy
    primary = (*d.OLD, *(k for k in book if k not in d.OLD))
    assert focus <= set(primary)
    for j, tag in enumerate(primary):
        if j % 25 == 0:
            print("合账", j, "/", len(primary), flush=True)
        if tag in book:
            plans.extend(d.encode(book[tag], tag))
        walk = isinstance(book.get(tag), dict)
        full = tag in focus
        for start in (
            (START, RECENT) if walk else (START, RECENT, MAIN, EARLY, 20170101)
        ):
            if start == 20170101 and not full:
                continue
            obj = old if start == EARLY else env
            for mode in (
                SCENES
                if start == START and full
                else (
                    ("matched", "direct", "five", "joint", "late")
                    if start in (START, RECENT)
                    else ("matched", "direct")
                )
            ):
                g, yn, risk_rows = year_set(
                    obj,
                    tag,
                    start,
                    mode,
                    mode == "matched" and start in (START, MAIN, RECENT),
                )
                modes.extend(yn)
                measured.extend(risk_rows)
                if start != START or mode != "matched":
                    continue
                if tag in d.OLD:
                    np.testing.assert_allclose(
                        g[reports.DAILY], paths[tag][reports.DAILY], atol=1.0e-10
                    )
                curves.append(daily(g, tag))
                if tag in book:
                    detail = audit.validate(env, book[tag], START, mode)
                else:
                    detail = prior_ledger(env, tag, g)
                summary.append(diagnostics(tag, g, detail))
                save_part(details, detail, tag, env)
        if full and tag in book:
            for mode in ("joint", "late", "joint_late"):
                g, led = env.inspect(tag, START, mode)
                compared.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        tickets=len(led["orders"]),
                        closed_parts=len(led["parts"]),
                        **metrics.measure(g),
                    )
                )
    out = dict(
        annual=pd.DataFrame(modes),
        nav=pd.concat(curves, ignore_index=True),
        risk=pd.DataFrame(measured),
        overview=pd.DataFrame(summary),
        verify=diff,
        second=pd.DataFrame(compared),
        policy=pd.DataFrame(plans),
    )
    out.update({k: pd.concat(v, ignore_index=True) for k, v in details.items()})
    assert not out["annual"].duplicated(["tag", "origin", "mode", "year"]).any()
    assert out["deals"].groupby(["tag", "buy"]).size().max() == 1
    return out, {"annual", "nav", "risk", *details}

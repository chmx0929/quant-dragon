"""只用已经通过穿价的份额做部分执行压力。买单不追买，余卖单保留原始到期与提价时钟。"""

from __future__ import annotations

from math import log

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import metrics

from . import audit, limits
from . import design as d
from . import portfolios as pf
from . import readouts as ro

PIN = "6c7427f169f05ab56fadcc4a83f4df165c69f0d64255be95a0b98d8a6fd2395b"
TRIALS = (
    ("matched", "full", 1.0),
    ("matched", "buy", 0.5),
    ("matched", "sell", 0.5),
    ("matched", "both", 0.5),
    ("matched", "continuous", 0.5),
    ("matched", "thin", 0.5),
    ("matched", "both", 0.25),
    ("matched", "both", 0.75),
    ("joint", "full", 1.0),
    ("joint", "both", 0.5),
    ("joint", "continuous", 0.5),
)
PANEL = tuple(
    k
    for k in (*ro.ALL, *pf.FOCUS)
    if k != "Original" and not k.startswith(("Walk_", "R_", "SR_", "BR_"))
)
GROUP = tuple(
    f"U_{family}_{rule}_{objective}"
    for family in d.FAMILY
    for rule in ("full", "free", "spread", "away")
    for objective in ("gain", "score", "sharpe")
)


def restored(env):
    pf.attach(env)
    _, book = limits.policies()
    env.policy.update(book)
    for tag in ("v4", "W", "K15W"):
        arm = env.q[tag]
        p = d.Leg(
            d.ARMS.index(tag),
            arm.la + 50,
            arm.br,
            arm.life_l,
            arm.life_b,
            arm.trail,
            arm.lift,
            arm.wait,
        )
        env.policy[tag] = d.Pair(p, p)
    return env


def outcome(request, side, ratio):
    apply = (
        side == request["action"]
        or side == "both"
        or (side == "continuous" and not request["opening"])
        or (side == "thin" and not request["direct"] and request["depth"] < 5)
    )
    return ratio if apply else 1.0


def one(env, p, mode, kind, ratio, control):
    led, orders, path, closed = audit.validate(
        env, p, mode=mode, view=control, partial=lambda req: outcome(req, kind, ratio)
    )
    # 重新按股按日合并。本侧尚未卖完时不进入整户胜率。
    exchanges = orders[orders.px > 0]
    seen = exchanges[exchanges.action == "buy"]
    sold = exchanges[exchanges.action == "sell"].copy()
    sold["piece"] = sold.ratio * sold.fraction
    stock = sold.groupby(["wallet", "signal"]).piece.sum()
    assert not sold.duplicated(["day", "signal", "wallet", "part"]).any()
    assert (sold.age >= 2).all() and (sold.day > sold.decided).all()
    assert (stock <= 1.0 + 1.0e-10).all()
    np.testing.assert_allclose(
        stock.reindex(pd.MultiIndex.from_frame(closed[["wallet", "signal"]])),
        1.0,
        atol=1.0e-10,
    )
    positions = path[path.used > 0].copy()
    assert len(seen) == len(positions)
    restored_cash = 1.0 + (led.release - led.used).cumsum()
    np.testing.assert_allclose(led.cash, restored_cash, atol=1.0e-9)
    asset = path.groupby("day").value.sum().reindex(led.index, fill_value=0.0)
    np.testing.assert_allclose(led.cash + asset, led.nav, atol=1.0e-9)
    np.testing.assert_allclose(path.growth.sum(), log(led.nav.iloc[-1]), atol=1.0e-9)
    assert (led.used <= led.cash.shift(fill_value=1.0) + 1.0e-10).all()
    assert (led.used <= (led.reserved * led.nav).shift(fill_value=0.0) + 1.0e-10).all()
    origin = positions.groupby(["signal", "symbol"]).used.agg(["size", "sum"])
    accepted = closed.groupby(["signal", "symbol"]).agg(
        n=("buy", "size"), release=("value", "sum"), last=("sell", "max")
    )
    joined = origin.join(accepted)
    sold_all = joined[joined["size"] == joined.n].copy()
    sold_all["won"] = sold_all.release > sold_all["sum"] * (1 + 1.0e-11)
    led[["sold", "won"]] = (
        sold_all.groupby("last")
        .won.agg(["size", "sum"])
        .reindex(led.index, fill_value=0)
        .to_numpy(int)
    )
    led["bought"] = (
        positions.groupby("buy")
        .size()
        .reindex(led.index, fill_value=0)
        .gt(0)
        .astype(int)
    )
    assert (led.held == (led.bought - led.sold).cumsum()).all()
    led["gross"] = 1.0 - led.cash / led.nav
    led["orders"] = led[["l", "r"]].eq(1).sum(axis=1)
    led["added"] = 0
    if kind == "full":
        v = "nav used release held bought sold won cash reserved delayed".split()
        np.testing.assert_allclose(led[v], control[0][v], atol=1.0e-9, rtol=1.0e-10)
    delay = sold.fraction < 1.0
    assert sold[delay].groupby(["wallet", "signal", "part"]).size().le(1).all()
    held = len(positions) - len(closed)
    pending = float(1 - stock.sum() / len(positions))
    if not held:
        assert abs(pending) < 1.0e-10
    summary = dict(
        mode=mode,
        trial=kind,
        ratio=ratio,
        partial_buy=int(seen.fraction.lt(1.0).sum()),
        partial_sell=int(delay.sum()),
        wallet_open=held,
        unsettled_share=pending,
        sell_dates=sold.day.nunique(),
        **metrics.measure(led),
    )
    return summary, led, orders


def run(env):
    d.verify("PARTIAL_PLAN.md", PIN)
    restored(env)
    original = pf.overview()
    history = []
    annual = []
    controls = []
    seen = {}
    paths = []
    orders = []
    save = (
        "B_KK_atr50_25",
        "ST_KK_free_reg",
        "U_KK_free_gain",
        "U_KK_spread_score",
        "Four_H_Kpair",
        "U_KK_full_score",
    )
    for tag in (*PANEL, *GROUP):
        p = env.policy[tag]
        if p not in seen:
            pivot = {}
            for mode in ("matched", "joint"):
                reference = env.pair(tag, mode=mode)
                pivot[mode] = reference
                if tag in d.OLD:
                    old = env.old(tag, mode=mode)
                    check = "nav used release held bought sold won cash".split()
                    np.testing.assert_allclose(
                        old[check], reference[0][check], atol=1.0e-9
                    )
                if mode == "matched" and tag in original.index:
                    np.testing.assert_allclose(
                        original.at[tag, "gain"],
                        reference[0].nav.iloc[-1] - 1,
                        atol=1.0e-9,
                    )
            seen[p] = []
            for mode, kind, ratio in TRIALS:
                record, g, tickets = one(env, p, mode, kind, ratio, pivot[mode])
                seen[p].append((record, metrics.years(g)))
                active = next((v for v in save if env.policy[v] == p), None)
                if (
                    active
                    and mode == "matched"
                    and kind in ("continuous", "sell", "both")
                    and ratio == 0.5
                ):
                    paths.append(g.reset_index().assign(tag=active, trial=kind))
                    orders.append(tickets.assign(tag=active, trial=kind))
        controls.append(dict(tag=tag, unique=list(seen).index(p)))
        for record, ys in seen[p]:
            history.append(dict(tag=tag, **record))
            annual.extend(
                dict(
                    tag=tag,
                    mode=record["mode"],
                    trial=record["trial"],
                    ratio=record["ratio"],
                    **r,
                )
                for r in ys
            )
    return dict(
        cases=pd.DataFrame(history),
        macros=pd.DataFrame(controls),
        annual=pd.DataFrame(annual),
        paths=pd.concat(paths, ignore_index=True),
        tickets=pd.concat(orders, ignore_index=True),
    ), {"paths", "annual", "tickets"}

"""跨年连续账户、独立起点、单笔和成交证据。基准逐项对上一轮，不改旧结果。"""

from __future__ import annotations
from pathlib import Path
import numpy as np
import pandas as pd

from research.board_v4_20261220.accounts import daily, ledger, split, brief
from research.auction_v4_20261219.guarded import maturity
from research.auction_v4_20261219.tranches import ledger as independent
from research.auction_v4_20261219.risk import diagnostics, equalize
from research.auction_v4_20261219.fills import replay
from .signals import V, H, S, B, MAIN, G, R

HERE = Path(__file__).resolve().parent
PREV = HERE.parent / "board_v4_20261220" / "results"
PRINCIPAL = (
    V,
    H,
    S,
    B,
    "C",
    "A",
    "F",
    "K",
    "Q",
    "D",
    "P",
    "split_price",
    "W",
    "W_fixed",
    "W_soft",
    "Q_size",
)
DETAILS = (
    V,
    H,
    S,
    B,
    "C",
    "A",
    "K",
    "Q",
    "D",
    "P",
    "split_price",
    "W",
    "W_fixed",
    "W_soft",
    "Q_size",
)


def assess(item, start, mode, stress=False):
    a, (b, rule, k) = item
    assert rule[0] == 0 and rule[4] in (0, 1)
    x, deals, _, state = independent(
        a.x,
        a.p,
        start,
        (0.0, float(rule[3] > 0)),
        mode,
        minute=stress,
        scale=k,
        offer=(1, rule[2], rule[3], -33, 0),
        allow=maturity,
    )
    if mode in ("minute", "repair"):
        x["used"] = np.where(x.bought > 0, x.cash.shift() - x.cash, 0.0)
        return x, state, None
    y = b.frame(start, rule, mode)
    cols = [j for j in x.columns if j != "verify"]
    np.testing.assert_allclose(x[cols], y[cols], rtol=1e-10, atol=1e-10)
    return y, state, np.max(np.abs(x[cols].to_numpy() - y[cols].to_numpy()))


def basic(q, calendar, early=False, extra=(), summary_only=False):
    intervals = (
        [(20110101, 0), (20110101, 20140101), (20140101, 0)]
        if early
        else [
            (20170101, 20200101),
            (20170101, 20230101),
            (MAIN, G),
            (MAIN, 0),
            (20220101, 0),
            (G, 0),
            (G, 20250101),
            (20240101, 0),
            (20250101, 0),
            (R, 0),
            (20260101, 0),
        ]
    )
    rows = []
    years = []
    trades = []
    navs = []
    for label, item in {**q, **calendar}.items():
        for start, stop in intervals:
            if label in calendar and start < G:
                continue
            for mode in ("matched", "direct"):
                f = daily(item, start, mode, stop or None)
                records = list(split(f, label))
                current = records[-1]
                rows.append(dict(start=start, stop=stop, mode=mode, **current))
                if not stop and start in (MAIN, G, R, 20110101):
                    years.extend(dict(origin=start, mode=mode, **r) for r in records)
                    if (
                        mode == "matched"
                        and not early
                        and (label in (*DETAILS, *extra) or label in calendar)
                    ):
                        tr = ledger(item, f, start)
                        tr.insert(0, "start", start)
                        tr.insert(0, "tag", label)
                        trades.append(tr)
        if not early and (label in (*DETAILS, *extra) or label in calendar):
            for s in [G] if label in calendar else [MAIN, G, R]:
                z = daily(item, s)
                navs.append(z.nav.rename((s, label)))
    summary = pd.DataFrame(rows)
    yr = pd.DataFrame(years)
    if early or summary_only:
        return summary, yr
    tr = pd.concat(trades, ignore_index=True)
    navfiles = []
    for s in (MAIN, G, R):
        navfiles.append(
            pd.concat([n.rename(n.name[1]) for n in navs if n.name[0] == s], axis=1)
            .reset_index()
            .assign(start=s)
        )
    return dict(
        periods=summary,
        annual=yr,
        trades=tr,
        nav=pd.concat(navfiles, ignore_index=True),
    )


def reconcile(out):
    names = [V, H, S]
    needed = ("n", "w", "win", "gain", "dd")
    check = []

    def verify(kind, old, new, cols):
        assert old.index.is_unique and new.index.is_unique and len(old) > 0
        n = new.loc[old.index]
        for fld in cols:
            if old[fld].dtype == "object":
                assert old[fld].fillna("").equals(n[fld].fillna("")), (kind, fld)
            else:
                np.testing.assert_allclose(old[fld], n[fld], atol=1e-9, rtol=1e-10)
        check.append(dict(table=kind, rows=len(old), fields=len(cols)))

    old = pd.read_csv(PREV / "annual.csv")
    annual = out["annual"]
    verify(
        "annual",
        old[old.tag.isin(names)].set_index(["tag", "year"]),
        annual[(annual.origin == MAIN) & (annual["mode"] == "matched")].set_index(
            ["tag", "year"]
        ),
        [k for k in old if k not in ("tag", "year")],
    )
    old = pd.read_csv(PREV / "trades.csv")
    verify(
        "trades",
        old[old.tag.isin(names)].set_index(["tag", "buy"]),
        out["trades"].query("start==@MAIN").set_index(["tag", "buy"]),
        [k for k in old if k not in ("tag", "buy")],
    )
    for data, sub in [("smooth", [S]), ("controls", [V, H])]:
        old = pd.read_csv(PREV / (data + ".csv"))
        known = old[
            old.tag.isin(sub)
            & old.start.isin([20110101, MAIN, G, R])
            & old.end_exclusive.eq(0)
            & old["mode"].isin(["matched", "direct"])
        ]
        verify(
            data,
            known.set_index(["tag", "start", "mode"]),
            out["periods"].query("stop==0").set_index(["tag", "start", "mode"]),
            list(needed),
        )
    return pd.DataFrame(check)


def execution(q, extra=()):
    risk = []
    evidence = []
    depth = []
    same = []
    cache = {}
    for s in (MAIN, G, R):
        for tag in (*PRINCIPAL, *extra):
            item = q[tag]
            a, (b, r, k) = item
            for mode in (
                "matched",
                "direct",
                "minute",
                "tick",
                "open",
                "miss",
                "late",
                "adverse",
                "locked",
            ):
                if mode in ("matched", "direct", "minute"):
                    f, state, error = assess(item, s, mode, mode == "matched")
                    more = dict(error=error)
                    if mode == "matched":
                        more.update(
                            intraday=state["worst_dd"],
                            mark_dd=state["mark_dd"],
                            exposure=state["days"],
                            bars=state["matched"],
                            day=state["worst_day"],
                            minute=state["worst_hhmm"],
                        )
                    last = list(split(f, tag))[-1]
                    summary = {var: last[var] for var in ("win", "n", "w")}
                    summary.update(**diagnostics(f), **more)
                    if mode in ("matched", "direct"):
                        for reference in (V, S, "C"):
                            target = diagnostics(daily(q[reference], s, mode))
                            for feature in ("mean", "vol"):
                                p = equalize(a, f, k, r, s, mode, target, feature)
                                if p is not None:
                                    same.append(
                                        dict(
                                            start=s,
                                            tag=tag,
                                            mode=mode,
                                            base=reference,
                                            metric=feature,
                                            relative=(1 + p["gain"])
                                            / (1 + target["gain"])
                                            - 1,
                                            **p,
                                        )
                                    )
                else:
                    summary = brief(item, s, mode)
                risk.append(dict(start=s, mode=mode, tag=tag, **summary))
            for kind in (
                "plain",
                "three",
                "five",
                "five_full",
                "short_price",
                "price",
                "fen",
                "only_buy",
                "only_sell",
                "missing",
                "eight",
            ):
                qv, tickets = replay(b, s, r, kind, cache, details=kind == "plain")
                depth.append(
                    dict(
                        start=s,
                        tag=tag,
                        scene=kind,
                        missed=sum(t["missed"] for t in tickets),
                        **qv,
                    )
                )
                if kind == "plain":
                    evidence.extend(
                        dict(start=s, tag=tag, **ticket) for ticket in tickets
                    )
                    assert qv["n"] == brief(item, s)["n"]
                    assert all(z["extra"] > 0 for z in tickets)
    return dict(
        stress=pd.DataFrame(risk),
        risk=pd.DataFrame(same),
        depth=pd.DataFrame(depth),
        tickets=pd.DataFrame(evidence),
    )

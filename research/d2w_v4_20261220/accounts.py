"""逐年复利、独立起点、原档对齐和年度选择。所有新规则只读收盘当时的截面。"""

from __future__ import annotations

from collections import deque
from math import prod

import numpy as np
import pandas as pd

from research.board_v4_20261220.accounts import daily, split, summary
from research.ladder_v4_20261220.comparisons import basic
from research.ladder_v4_20261220.focus import series

from .designs import MAIN, NAMES, G, R, S, V, decode, prior

PRIOR = (V, S, "W")
OUTSIDE = ("K_A", "K_Best", "K_Stable")
EXTRA = ("Safety", "AllWeather", "ExecPre", "Exec24", "Exec25")
PRINCIPAL = (
    *NAMES,
    *OUTSIDE,
    *EXTRA,
    "Lean",
    "Guard",
    "Best",
    "Stable",
    "Balance",
    "Pre",
    "Post24",
    "Post25",
    "Main",
    "Recent",
)
STUDY = (
    V,
    S,
    "D2",
    "W",
    "A",
    "P",
    "E",
    "AP",
    "AE",
    "PE",
    "APE",
    "Best",
    "Stable",
    "Balance",
    "Lean",
    "Guard",
)


def use(lab, index):
    skip = series(lab.u, "K")
    extra = {k: lab.make(decode(index[k[2:]]), flag=skip, skip=True) for k in OUTSIDE}
    return {
        **lab.fixed(),
        **{k: lab.make(decode(v)) for k, v in index.items() if k != "Max"},
        **extra,
    }


def replay(lab, book, start=G, mode="matched", stop=None, allow=None):
    """从信号日股票列独立结算。若年末持仓，卖点与申卖价继承发单时的规则。"""
    from research.regime_v4_20261219.engine import quote

    days = lab.days
    low = days.searchsorted(start)
    end = days.searchsorted(stop or 20990101)
    history = [deque(maxlen=12), deque(maxlen=12)]
    peak = cash = 1.0
    src = tag = lot = due = None
    budget = cost = best = 0.0
    improve = False
    records = []
    for i in range(low, end):
        day = int(days[i])
        sold = bought = order = held = deferred = win = 0
        paid = exit_price = bid = ask = 0
        gain = used = fraction = 0.0
        value = 0.0
        if src is not None:
            a, (b, rule, _) = book[tag]
            p = b.p[src]
            sid = int(p[0])
            side = int(sid < 0)
            bar = quote(a.x.bars, sid, i - src, day)
            ref, op, hi, lo, _, cap, floor = map(int, bar[:7])
            valid = 0 < floor < ref < cap < 9999900
            direct = bool(bar[12]) and (mode == "matched" or day >= R)
            if lot is None:
                assert i == src + 1 and 0 < budget <= 1
                if valid and bar[9]:
                    bid = min((ref * (10000 + int(p[1])) - 1) // 10000, cap - 1)
                    if (
                        bid >= floor
                        and floor <= op <= cap
                        and 0 < lo < bid
                        and (
                            allow is None
                            or allow(a, day, sid, bid, True, bool(direct and op < bid))
                        )
                    ):
                        paid = min(bid, op if direct else hi)
                        used = cash * budget * paid / bid
                        cash -= used
                        cost = paid * 0.01 * bar[7]
                        lot = used / cost
                        best = cost
                        due = None
                        bought = 1
                if not bought:
                    src = None
            elif due is not None and i >= due:
                assert i >= src + 2
                if valid:
                    ask = floor
                    if improve and i - due < rule[3]:
                        ask = max(
                            floor,
                            min(
                                cap - 1, (ref * (10000 + int(rule[2])) + 9999) // 10000
                            ),
                        )
                    tradable = bar[10] or (bar[11] and op == floor)
                    if (
                        tradable
                        and hi > ask
                        and lo > 0
                        and bar[7] > 0
                        and (
                            allow is None
                            or allow(a, day, sid, ask, False, bool(direct and op > ask))
                        )
                    ):
                        exit_price = max(ask, op if direct else lo)
                if exit_price:
                    sold = 1
                    got = exit_price * 0.01 * bar[7]
                    cash += lot * got
                    gain = got / cost - 1.0
                    history[side].append(1 + gain)
                    win = int(gain > 1e-11)
                    src = lot = None
                else:
                    deferred = 1
            if lot is not None:
                held = 1
                mark = bar[8]
                assert mark > 0
                value = lot * mark
                best = max(best, mark)
                maturity = (i - src) >= p[2]
                trailing = p[3] > 0 and mark <= best * (1 - p[3] / 100 + 1e-11)
                if due is None and (maturity or trailing):
                    due = i + 1
                    improve = maturity and rule[3] > 0 and b.calm[i]
        nav = cash + value
        peak = max(nav, peak)
        active = tag if held or sold else ""
        selected = book["choose"](day)
        if src is None:
            terms = book[selected][1][0].p[i]
            if terms[0]:
                hist = history[int(terms[0] < 0)]
                reduced = len(hist) == 12 and prod(hist) < 1.0 - 1e-11
                fraction = budget = terms[6 if reduced else 5]
                order = 1
                src = i
                tag = selected
        records.append(
            dict(
                day=day,
                nav=nav,
                cash=cash,
                drawdown=1 - nav / peak,
                held=held,
                bought=bought,
                sold=sold,
                deferred=deferred,
                order=order,
                fraction=fraction,
                win=win,
                gain=gain,
                bid1=bid,
                px1=paid,
                ask=ask,
                sold_fen=exit_price,
                used=used,
                new_policy=selected,
                carried=active,
            )
        )
    return pd.DataFrame(records).set_index("day")


SWITCH = {
    "walk": ("Pre", "Post24", "Post25"),
    "walk_fixed": ("Pre_fixed", "Post24_fixed", "Post25_fixed"),
    "walk_stress": ("ExecPre", "Exec24", "Exec25"),
}


def calendar(q, labels):
    def choice(day):
        return labels[2 if day >= 20260101 else (1 if day >= 20250101 else 0)]

    return {**q, "choose": choice}


def history(lab, q):
    checked = []
    walk = []
    nav = []
    for mode in ("matched", "direct"):
        for k, item in q.items():
            f = replay(lab, {k: item, "choose": lambda d: k}, MAIN, mode)
            old = daily(item, MAIN, mode)
            cols = [c for c in f if c not in ("new_policy", "carried")]
            np.testing.assert_allclose(
                f[cols], old[cols], rtol=1e-10, atol=1e-10, err_msg=k
            )
            checked.append(
                dict(
                    tag=k,
                    mode=mode,
                    rows=len(f),
                    error=np.abs(f[cols].to_numpy() - old[cols].to_numpy()).max(),
                )
            )
        for name, labels in SWITCH.items():
            book = calendar(q, labels)
            f = replay(lab, book, G, mode)
            nav.append(f.reset_index().assign(tag=name, mode=mode))
            walk.extend(dict(mode=mode, origin=G, **r) for r in split(f, name))
            for stop in (20250101, 20260101):
                before = replay(lab, book, G, mode, stop)
                pd.testing.assert_frame_equal(before, f.loc[: stop - 1])
    return dict(
        alternate_clock=pd.DataFrame(checked),
        walk=pd.DataFrame(walk),
        walk_ledger=pd.concat(nav, ignore_index=True),
    )


def verify_base(out):
    tests = []

    def compare(old, new, index, cols, name):
        assert len(old) > 0
        ref = old.set_index(index)
        cand = new.set_index(index)
        assert ref.index.is_unique and cand.index.is_unique
        z = cand.loc[ref.index]
        for k in cols:
            if ref[k].dtype == "object":
                assert list(ref[k].fillna("")) == list(z[k].fillna("")), k
            else:
                np.testing.assert_allclose(ref[k], z[k], atol=1e-9, rtol=1e-10)
        tests.append(dict(source=name, rows=len(ref), fields=len(cols)))

    for name, keys in [
        ("annual", ["tag", "origin", "year", "mode"]),
        ("trades", ["tag", "start", "buy"]),
        ("periods", ["tag", "start", "stop", "mode"]),
    ]:
        old = prior(name)
        old = old.assign(tag=old.tag.replace({"W_fixed": "K_A"}))
        old = old[old.tag.isin((*PRIOR, "K_A"))]
        new = out[name]
        compare(old, new, keys, [k for k in old if k not in keys], name)
    old = prior("simpler", "components")
    old = old[(old.rule == "D2") & (old.source == "price")]
    new = out["periods"]
    new = new[new.tag == "D2"]
    compare(
        old,
        new,
        ["start", "stop", "mode"],
        ["w", "n", "win", "dd", "gain", "orders"],
        "D2",
    )
    return pd.DataFrame(tests)


def annual(lab, q, early):
    out = basic(q, {}, extra=tuple(q))
    old, yr = basic(early, {}, True)
    for label, x in [("annual", yr), ("periods", old)]:
        out[label] = pd.concat([out[label], x], ignore_index=True)
    out["check"] = verify_base(out)
    out.update(history(lab, q))
    out["annual"] = pd.concat([out["annual"], out["walk"]], ignore_index=True)
    yr = out["annual"]
    for _, g in yr.groupby(["origin", "tag", "mode"]):
        total = g[g.year == 0].iloc[0]
        pieces = g[g.year > 0]
        assert total.n == pieces.n.sum() and total.w == pieces.w.sum()
        assert total.dd >= pieces.dd.max() - 1e-10
        np.testing.assert_allclose(
            1 + total.gain, np.prod(1 + pieces.gain), rtol=1.0e-11
        )
    tail = []
    for name, item in q.items():
        for mode in ("direct", "matched"):
            f = daily(item, MAIN, mode)
            old = f[f.index < G].iloc[-1]
            tail.append(
                dict(tag=name, mode=mode, **summary(f.loc[G:], old.nav, old.name))
            )
    out["carry"] = pd.DataFrame(tail)
    return out

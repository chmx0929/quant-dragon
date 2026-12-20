"""仅用一张买单、一张卖单的仓位与报价组合。不影响正式预留和卖单。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .config import filehash, HERE, STARTS, CUT, DIRECT, write
from .balance import MAIN, weighted
from .guarded import History, BASE, maturity
from .feedback import feedback, signal, plans, MODES
from .tranches import ledger
from .evaluate import intervals
from .exposure import scale, stats
from .risk import diagnostics, equalize, METRICS
from .reoffer import policy

PIN = "500af941e6b42af04f9d7decc9901f0425590253af2630b95ac4ff7e6a42c1cb"
R25 = policy(25, 2)
MAIN_NAMES = ("v4", "R25", "D20half", "hybrid", "reserve", "steady", "steady95")
STUDY = (*MAIN_NAMES, "strict", "fresh")
SIMPLE = ("v4", "R25", "D20half", "hybrid", "reserve")
FULL = (
    "v4",
    "R25",
    "D20half",
    "hybrid",
    "reserve",
    "steady",
    "steady95",
    "strict",
    "fresh",
    "active",
)


def strategies(a, s):
    assert filehash(HERE / "SINGLE_PLAN.md") == PIN
    weights, meta = plans(a)
    f = feedback(a)
    z = meta.stock.to_numpy()
    plain = np.ones(len(a.days))
    active = 1.0 + 0.5 * (z - 1.0)

    def qualified(source="symmetric", cold=False):
        seen = f[f.signal >= s] if cold else f
        return np.where(signal(a.days, seen, source) > 0, active, 1.0)

    w = qualified()
    np.testing.assert_array_equal(scale(w), weights["d20half"])
    options = {
        "v4": (BASE, plain),
        "R25": (R25, plain),
        "D20half": (BASE, w),
        "hybrid": (R25, w),
        "reserve": (R25, 0.95 * w),
        "fixed95": (BASE, 0.95 * plain),
        "offer95": (R25, 0.95 * plain),
        "active": (BASE, active),
        "steady": (R25, active),
        "steady95": (R25, 0.95 * active),
        "strict": (R25, qualified("matched")),
        "direct": (R25, qualified("direct")),
        "fresh": (R25, qualified(cold=True)),
        "start95": (R25, 0.95 * qualified(cold=True)),
        "full": (R25, np.where(meta.peer.to_numpy() > 0, z, 1.0)),
        "no_extra": (R25, np.minimum(1.0, w)),
        "half_only": (BASE, 0.95 * w),
        "fixed55": (BASE, plain * 1.1),
        "fixed60": (BASE, plain * 1.2),
    }
    return {
        tag: (weighted(a, scale(k)), r, scale(k)) for tag, (r, k) in options.items()
    }


def checked(original, start, triple, mode="matched", audit=False):
    b, r, w = triple
    proof = mode in ("matched", "minute", "repair", "direct", "miss", "open")
    proxy = mode in ("repair", "minute")
    t = []
    extra = {}
    if not proxy:
        f = b.frame(start, r, mode)
    if proof:
        g, t, _, state = ledger(
            original.x,
            original.p,
            start,
            (0.0, float(r == R25)),
            mode,
            minute=audit,
            scale=w,
            allow=maturity,
            offer=(1, 25, 2, -33, 0),
        )
        if proxy:
            g["used"] = np.where(g.bought > 0, g.cash.shift() - g.cash, 0.0)
            f = g
        else:
            cols = [c for c in g if c != "verify"]
            np.testing.assert_allclose(g[cols], f[cols], rtol=2e-10, atol=1e-10)
            extra["error"] = np.max(np.abs(g[cols].to_numpy() - f[cols].to_numpy()))
        if audit:
            extra.update(
                intraday=state["worst_dd"],
                mark_dd=state["mark_dd"],
                bad_day=state["worst_day"],
                bad_bar=state["worst_hhmm"],
                bars=state["matched"],
                exposed=state["days"],
            )
    return f, t, extra


def match(a, s, mode, tag, triple, candidate):
    b, r, k = triple
    original = a.frame(s, BASE, mode)
    for adjust in ("v4", "candidate"):
        if adjust == "v4":
            frame, rule, weights, target = (
                original,
                BASE,
                np.ones(len(k)),
                diagnostics(candidate),
            )
        else:
            frame, rule, weights, target = candidate, r, k, diagnostics(original)
        for criterion in METRICS:
            result = equalize(a, frame, weights, rule, s, mode, target, criterion)
            if result is not None:
                ratio = (1 + result["gain"]) / (1 + target["gain"])
                yield dict(
                    start=s,
                    tag=tag,
                    mode=mode,
                    adjust=adjust,
                    metric=criterion,
                    **result,
                    advantage=(1 / ratio if adjust == "v4" else ratio) - 1,
                )


def evaluate():
    records, annual, deals, prices, risk = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            scenarios = strategies(a, s)
            daily = {}
            for tag, triple in scenarios.items():
                for mode in (
                    MODES if tag in FULL else ("matched", "direct", "miss", "late")
                ):
                    rec = dict(start=s, mode=mode, tag=tag)
                    audit = mode == "matched" and s in (MAIN, CUT, DIRECT)
                    if tag in FULL:
                        f, t, extra = checked(a, s, triple, mode, audit)
                    else:
                        f = triple[0].frame(s, triple[1], mode)
                        t = []
                        extra = {}
                    if mode == "matched" and tag in FULL:
                        daily[tag] = f.nav
                        if s in (MAIN, 20110101, 20170101, DIRECT):
                            annual.extend(dict(**rec, **r) for r in intervals(f))
                        if s in (MAIN, DIRECT):
                            deals.extend(dict(**rec, **r) for r in t)
                    if (
                        tag in MAIN_NAMES
                        and tag != "v4"
                        and (
                            mode == "matched"
                            or (mode in ("direct", "miss") and s in (MAIN, DIRECT))
                        )
                    ):
                        risk += list(match(a, s, mode, tag, triple, f))
                    if mode == "matched":
                        ref = a.frame(s, triple[1])
                        cols = [
                            "bought",
                            "sold",
                            "win",
                            "order",
                            "trigger",
                            "sid",
                            "deferred",
                        ]
                        np.testing.assert_array_equal(f[cols], ref[cols])
                        np.testing.assert_allclose(
                            f.gain, ref.gain, rtol=1.0e-10, atol=1.0e-12
                        )
                        extra.update(
                            reduced=int(
                                ((ref.fraction > 0) & (ref.fraction < 0.5)).sum()
                            )
                        )
                    records.append(dict(**rec, **stats(f), **extra))
            if s in (MAIN, DIRECT):
                z = pd.DataFrame(daily).reset_index()
                z.insert(0, "start", s)
                prices.append(z)
    write("single_nav", pd.concat(prices, ignore_index=True))
    write("single_trades", deals)
    write("single_year", annual)
    write("single_risk", risk)
    v = write("single", records)
    print(
        v[v.start.eq(MAIN) & v["mode"].eq("matched")][
            ["tag", "gain", "dd", "n", "w", "intraday", "mean_weight", "volatility"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()

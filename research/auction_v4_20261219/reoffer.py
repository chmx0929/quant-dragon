"""只改变常规到期报卖的最低接受价。未看涨跌和开盘价就必须确定公式。"""

from __future__ import annotations
from copy import copy
from itertools import product
import numpy as np
import pandas as pd

from .config import HERE, filehash, write, STARTS, CUT, DIRECT
from .guarded import History, BASE, maturity
from .resilience import quick, compare
from .balance import MAIN
from .tranches import ledger
from .penetration import stricter, iter_fills
from .evaluate import intervals
from .exposure import stats

PIN = "d4bdfc52db2ca88ccfe68b68ed47ce00bb4ecf29bc3ab5cf30a53a48d62d6fab"
STEPS = (-100, -75, -50, -25, -10, -5, 0, 1, 5, 10, 15, 20, 25, 30, 35, 40, 50, 75, 100)
FOCUS = {
    "v4": (0, 0),
    "ref1": (0, 1),
    "ref2": (0, 2),
    "tiny1": (1, 1),
    "tiny2": (1, 2),
    "soft": (-25, 2),
    "single": (25, 1),
    "raise": (25, 2),
    "low": (15, 2),
    "high": (35, 2),
}


def policy(bp, ttl):
    return (0.0, 50, bp, ttl, 1) if ttl else BASE


def choices(a):
    assert filehash(HERE / "SELL_PLAN.md") == PIN
    tail = a.x.frame.drop_share
    options = {"all": np.ones(len(tail), bool), "base": a.calm}
    for n, level in product((1, 2, 3, 4, 5), (1.0, 1.5, 2.0, 2.5, 3.0)):
        flag = (tail.rolling(n).mean() < level * 0.01).to_numpy()
        if (n, level) == (3, 2.0):
            np.testing.assert_array_equal(flag, a.calm)
            continue
        options[f"calm{n}_{level}"] = flag
    return options


def scan(a, s, flags):
    b = copy(a)
    modes = ("matched", "open", "miss", "direct")
    ref = {mode: quick(a.run(s, BASE, mode)) for mode in modes}
    for name, active in flags.items():
        b.calm = active
        for bp, ttl in product(STEPS, (1, 2)):
            if name not in ("base", "all") and bp not in (0, 1, 15, 25, 35):
                continue
            rule = policy(bp, ttl)
            for mode in modes:
                f = b.run(s, rule, mode)
                z = quick(f)
                yield dict(
                    start=s,
                    condition=name,
                    bp=bp,
                    ttl=ttl,
                    mode=mode,
                    higher=np.sum((f[:, 21] > 0) & (f[:, 26] == 0)),
                    postponed=f[:, 11].sum(),
                    **compare(ref[mode], z),
                )


def omit(a, s, rule, tag):
    base = a.run(s, BASE)
    ref = quick(base)
    f = a.frame(s, rule)
    entries = f[(f.trigger == 1) & a.calm[a.days.searchsorted(s) :]]
    results = []
    z = np.zeros((len(a.days), 3))
    for d, t in entries.iterrows():
        b = copy(a)
        b.calm = a.calm.copy()
        loc = a.days.searchsorted(d)
        b.calm[loc] = False
        k = b.run(s, rule)
        sig = int(a.days[int(t.src)])
        code = a.x.stocks[abs(int(t.sid))]
        results.append(
            dict(
                start=s,
                tag=tag,
                kind="normal",
                signal=sig,
                code=code,
                day=int(d),
                **compare(ref, quick(k)),
            )
        )
    for d, t in f[(f.sold == 1) & (f.active == 1) & (f.late < rule[3])].iterrows():
        loc = a.days.searchsorted(d)
        z[loc, 2] = 2
        k = a.run(s, rule, shock=z)
        z[loc, 2] = 0
        sig = int(a.days[int(t.src)])
        code = a.x.stocks[abs(int(t.sid))]
        results.append(
            dict(
                start=s,
                tag=tag,
                kind="missed",
                signal=sig,
                code=code,
                day=int(d),
                **compare(ref, quick(k)),
            )
        )
    return results


def tradebook(a, s, bp, ttl, tag, mode):
    r = policy(bp, ttl)
    check = mode in ("matched", "minute", "repair", "direct", "open", "miss")
    proxy = mode in ("repair", "minute")
    audit = mode == "matched" and s in (MAIN, DIRECT)
    extra = {}
    orders = []
    deals = []
    if not proxy:
        f = a.frame(s, r, mode)
    if check:
        # 不在正式账户运行。通过独立逐笔模块算报价和现金。
        v, deals, _, state = ledger(
            a.x,
            a.p,
            s,
            (0.0, float(ttl > 0)),
            mode,
            minute=audit,
            offer=(1, bp, ttl, -33, 0),
            allow=maturity,
        )
        if proxy:
            v["used"] = np.where(v.bought > 0, v.cash.shift() - v.cash, 0.0)
            f = v
        else:
            cols = [c for c in v if c != "verify"]
            np.testing.assert_allclose(v[cols], f[cols], atol=2e-10, rtol=1e-10)
            extra["error"] = np.max(np.abs(v[cols].to_numpy() - f[cols].to_numpy()))
        if audit:
            extra.update(intraday=state["worst_dd"], minute=state["mark_dd"])
            for d, rec in f[(f.sold == 1) | (f.deferred == 1)].iterrows():
                loc = a.days.searchsorted(d)
                sid = abs(int(rec.sid))
                code = a.x.stocks[sid]
                q = a.x.bars.values[loc, a.x.bars.index[sid, 1]]
                hits = list(iter_fills(a, d, rec)) if rec.sold else []
                orders.append(
                    dict(
                        start=s,
                        tag=tag,
                        day=d,
                        signal=a.days[int(rec.src)],
                        code=code,
                        ref=q[0],
                        floor=q[6],
                        ask=rec.ask,
                        op=q[1],
                        high=q[2],
                        low=q[3],
                        verified=q[12],
                        offer=rec.active,
                        attempt=rec.late + 1,
                        filled=rec.sold_fen,
                        delayed=rec.deferred,
                        bars=hits[0]["bars"] if hits else 0,
                        first=hits[0]["first"] if hits else 0,
                    )
                )
    return f, deals, orders, extra


def run():
    paths, grid, events, orders, pressure, annual, deals = [], [], [], [], [], [], []
    for early in (False, True):
        a = History(early)
        flags = choices(a)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            grid += list(scan(a, s, flags))
            for tag, (bp, ttl) in FOCUS.items():
                r = policy(bp, ttl)
                for mode in (
                    "matched",
                    "open",
                    "direct",
                    "miss",
                    "minute",
                    "repair",
                    "tick",
                    "late",
                    "adverse",
                ):
                    f, t, o, extra = tradebook(a, s, bp, ttl, tag, mode)
                    rec = dict(start=s, tag=tag, mode=mode)
                    paths.append(dict(**rec, **stats(f), **extra))
                    if mode == "matched" and s in (MAIN, DIRECT):
                        annual.extend(dict(**rec, **y) for y in intervals(f))
                        deals.extend(dict(**rec, **g) for g in t)
                        orders += o
                if ttl and s in (MAIN, CUT, DIRECT):
                    events += omit(a, s, r, tag)
                    for kind, level in (
                        ("fen", 1),
                        ("fen", 2),
                        ("bp", 25),
                        ("bars", 2),
                        ("bars", 3),
                        ("bars", 5),
                    ):
                        v, lost = stricter(a, s, BASE, kind, level)
                        y, failed = stricter(a, s, r, kind, level)
                        pressure.append(
                            dict(
                                start=s,
                                tag=tag,
                                kind=kind,
                                level=level,
                                failed=len(failed),
                                v4fail=len(lost),
                                **compare(quick(v.to_numpy()), quick(y.to_numpy())),
                            )
                        )
    u = pd.DataFrame(grid)
    write("reoffer_grid", u[u.condition.isin(("all", "base"))])
    tests = []
    for (key, bp, ttl), d in u.groupby(["condition", "bp", "ttl"]):
        main = d[(d.start == MAIN) & d["mode"].eq("matched")].iloc[0]
        corr = d[d["mode"] != "direct"]
        tests.append(
            dict(
                condition=key,
                bp=bp,
                ttl=ttl,
                mean=corr.relative.mean(),
                minimum=corr.relative.min(),
                positive=(corr.relative > 1.0e-10).sum(),
                score=(corr.score_delta > 1.0e-10).sum(),
                main=main.relative,
                first=main.higher,
                late=main.postponed,
                tail=d[(d.start == DIRECT) & (d["mode"] == "matched")].relative.iloc[0],
            )
        )
    write("reoffer_summary", tests)
    write("reoffer_year", annual)
    write("reoffer_trades", deals)
    write("reoffer_forget", events)
    write("reoffer_orders", orders)
    write("reoffer_pressure", pressure)
    v = write("reoffer", paths)
    print(
        v[v.start.eq(MAIN) & v["mode"].eq("matched")][
            ["tag", "n", "w", "gain", "dd", "intraday", "deferred"]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    run()

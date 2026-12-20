"""打开历史后的探索，不属于 PLAN.md 的入围策略。逐项列出结果和失败条件。"""

from __future__ import annotations
import numpy as np

from .account import simulate, batches
from .config import (
    ZERO,
    PRIMARY,
    MODES,
    STARTS,
    DIRECT,
    base,
    read,
    states,
    marked,
    rule_label,
    grid,
    write,
    table,
)
from .select import score
from .evaluate import intervals, summary
from .verify import independent, timing

OFFER = (1, 25, 2, -33, 0)
VARIANTS = {
    "v4": (0, ZERO),
    "L25": (25, ZERO),
    "L50": (50, ZERO),
    "sell25": (0, OFFER),
    "L25_sell25": (25, OFFER),
    "L50_sell25": (50, OFFER),
    "L50_sell0": (50, (1, 0, 2, -33, 0)),
    "L50_sell25_once": (50, (1, 25, 1, -33, 0)),
}
MAIN = ("v4", "L50", "sell25", "L25_sell25", "L50_sell25")
BOTH = "L50_sell25"


def cooling(v, current=20, previous=60, level=95):
    today = v.rolling(current).sum()
    history = v.rolling(previous).sum().shift(1)
    return (
        (history > 0) & (today * (100 * previous) < current * level * history)
    ).to_numpy()


def set_bid(x, bp=0, mask=None):
    p = base(x)
    if mask is None:
        mask = cooling(x.frame["count"])
    p[mask, 1] -= bp
    return p


def terms(x, name):
    bp, r = VARIANTS[name]
    return set_bid(x, bp), r


def alternate(x, bp):
    """单独用列表的整数和做一次降温门核对。"""
    z = x.frame["count"].to_numpy(np.int64)
    p = base(x)
    for t in range(60, len(p)):
        if 60 * sum(z[t - 19 : t + 1]) < 19 * sum(z[t - 60 : t]):
            p[t, 1] -= bp
    return p


def discovery():
    """记录在同一历史中试过多少个卖法，不能把多重筛选后的某个点当作独立验证。"""
    rules = grid()
    stack, days = [], []
    for early in [False, True]:
        x = read(early)
        ranges = STARTS[-1:] if early else STARTS[:-1]
        z, n = batches(
            x, base(x), states(x), rules, [(s, 20270101) for s in ranges], PRIMARY[:2]
        )
        stack.append(z)
        days.append(n)
    z = np.concatenate(stack, axis=1)
    days = np.concatenate(days)
    delta = score(z, days)
    delta -= delta[:1].copy()
    edge = z[..., 0] / z[:1, ..., 0] - 1
    dev = table("development")
    i0 = int(np.flatnonzero((rules == OFFER).all(axis=1))[0])
    assert dev.policy.iloc[i0] == rule_label(OFFER)
    total = []
    for test, mask in (
        ("all", np.ones(len(dev), bool)),
        ("covered", dev.covered.to_numpy()),
        ("eligible", dev.eligible.to_numpy()),
    ):
        ok = mask & (np.arange(len(dev)) != 0)
        for domain, sel in (
            ("main", [1]),
            ("recent", [3, 4]),
            ("all", list(range(len(days)))),
        ):
            better = (edge[:, sel, :] > 1e-10).all(axis=(1, 2))
            joint = (delta[:, sel, :] > 1e-10).all(axis=(1, 2))
            total.append(
                dict(
                    set=test,
                    windows=domain,
                    n=ok.sum(),
                    gain=(ok & better).sum(),
                    score=(ok & joint).sum(),
                    both=(ok & better & joint).sum(),
                )
            )
    write("post_search", total)
    winners = (edge > 1e-10).all(axis=(1, 2)) | (delta > 1e-10).all(axis=(1, 2))
    details = []
    for i in np.flatnonzero(winners):
        rec = dict(
            policy=rule_label(rules[i]),
            eligible=dev.eligible.iloc[i],
            value=dev.value.iloc[i],
            worst_gain=edge[i].min(),
            worst_score=delta[i].min(),
        )
        for j, start in enumerate(STARTS):
            rec[f"relative_{start}"] = edge[i, j, 0]
            rec[f"open_{start}"] = edge[i, j, 1]
        details.append(rec)
    write("post_leaders", details)


def research():
    logs, checks, annual, items, offers, budget = [], [], [], [], [], []
    for early in (False, True):
        x = read(early)
        m = states(x)
        for tag, (level, r) in VARIANTS.items():
            p = set_bid(x, level)
            np.testing.assert_array_equal(p, alternate(x, level))
            nrows = timing(x, p, m, r, early) if tag in MAIN else 0
            checks.append(
                dict(
                    tag=tag,
                    early=early,
                    rows=nrows,
                    prefix=(len(p) - x.days.searchsorted(20110101)) if nrows else 0,
                )
            )
            for s in STARTS[-1:] if early else STARTS[:-1]:
                for mode in (*MODES[:-1], "repair", "minute"):
                    arg = dict(start=s, tag=tag, mode=mode)
                    audit = mode in (*PRIMARY, "repair", "minute")
                    use = mode == "matched" and s >= 20200101
                    if audit:
                        g, tr, state = independent(x, p, s, r, mode, minutes=use)
                    if mode in ("repair", "minute"):
                        logs.append(dict(**arg, **marked(g)))
                        continue
                    f = simulate(x, r, s, mode=mode, p=p, m=m)
                    error = np.nan
                    if audit:
                        assert f.index.equals(g.index)
                        np.testing.assert_allclose(
                            f[g.columns], g, rtol=1e-10, atol=1e-10
                        )
                        error = np.max(np.abs(f[g.columns].to_numpy() - g.to_numpy()))
                    info = dict(**arg, **summary(f), error=error)
                    if use:
                        info.update(
                            minute_coverage=state["matched"],
                            exposed=state["days"],
                            mark_dd=state["mark_dd"],
                            worst_dd=state["worst_dd"],
                        )
                    logs.append(info)
                    if mode == "matched" and s in (20200101, DIRECT) and tag in MAIN:
                        annual.extend(dict(**arg, **a) for a in intervals(f))
                        items.extend(dict(**arg, **deal) for deal in tr)
                        if s == 20200101 and tag in ("v4", BOTH):
                            for d, b in f.loc[f.attempt > 0].iterrows():
                                at = int(b.trigger_date)
                                offers.append(
                                    dict(
                                        tag=tag,
                                        date=d,
                                        signal=x.days[int(b.source)],
                                        code=x.stocks[abs(int(b.id))],
                                        trigger=x.days[at],
                                        ratio=m[at, 14] + 0.02,
                                        attempt=b.attempt,
                                        ref=b.ref,
                                        lower=b.floor,
                                        upper=b.ceil,
                                        ask=b.limit_sell,
                                        op=b.open,
                                        hi=b.high,
                                        lo=b.low,
                                        close=b.close,
                                        auction=b.proof,
                                        filled=b.sold_fen,
                                        delay=b.deferred,
                                    )
                                )
                            for d, b in f.loc[f.order > 0].iterrows():
                                t = x.days.searchsorted(d)
                                if t + 1 == len(p):
                                    continue
                                q = f.loc[x.days[t + 1]]
                                budget.append(
                                    dict(
                                        tag=tag,
                                        signal=d,
                                        code=x.stocks[abs(int(b.order_id))],
                                        branch="A" if b.order_id > 0 else "B",
                                        trade_day=x.days[t + 1],
                                        fraction=b.fraction,
                                        cap=p[t, 1],
                                        ref=q.ref,
                                        limit=q.limit,
                                        op=q.open,
                                        lo=q.low,
                                        hi=q.high,
                                        bought=q.bought,
                                        price=q.paid,
                                        used=q.cash_used / b.nav,
                                    )
                                )
    write("post_sales", items)
    write("post_prefix", checks)
    write("post_yearly", annual)
    write("post_offers", offers)
    write("post_bids", budget)
    df = write("post_metrics", logs)
    print(
        "独立核对",
        df.error.count(),
        "最大误差",
        df.error.max(),
        "逐日截断",
        sum(a["prefix"] for a in checks),
    )
    h = df[(df.start == 20200101) & (df["mode"] == "matched")]
    print(
        h[["tag", "w", "n", "gain", "dd", "deferred", "mark_dd", "worst_dd"]]
        .round(5)
        .to_string(index=False)
    )
    q = df[(df.start == DIRECT) & (df["mode"] == "matched")]
    print(
        q[["tag", "w", "n", "gain", "dd", "deferred", "mark_dd", "worst_dd"]]
        .round(5)
        .to_string(index=False)
    )


if __name__ == "__main__":
    discovery()
    research()

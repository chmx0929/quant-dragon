"""增益来源、单笔集中度、置换仓位与开关时序。事后对照不提供交易信号。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .config import STARTS, DIRECT, write
from .balance import MAIN
from .resilience import scenarios, SEED
from .guarded import History, BASE
from .feedback import feedback, signal


def transactions(a, s, policy, mode="matched"):
    log = a.frame(s, policy, mode)
    entries = log[log.bought > 0]
    exits = log[log.sold > 0]
    assert len(entries) == len(exits) and log.held.iloc[-1] == 0
    buy = entries.index.to_numpy()
    sell = exits.index.to_numpy()
    t = a.days.searchsorted(buy) - 1
    sig = a.days[t]
    stock = exits.gain.to_numpy()
    fraction = log.loc[sig].fraction.to_numpy()
    gross = entries.used.to_numpy() / log.nav.shift().loc[buy].to_numpy()
    assert (buy < sell).all() and (gross <= fraction + 1e-11).all()
    np.testing.assert_allclose(
        np.log1p(stock * gross).sum(), np.log(log.nav.iloc[-1]), atol=1e-10
    )
    side = (a.p[t, 0] < 0).astype(int)
    out = pd.DataFrame(
        dict(
            signal=sig,
            buy=buy,
            sell=sell,
            leg=side,
            code=a.x.stocks[abs(a.p[t, 0]).astype(int)],
            stock=stock,
            reserved=fraction,
            used=gross,
            account=gross * stock,
        )
    )
    return out


def effects(a, variants, s):
    rows, detail, annual = [], [], []
    v = transactions(a, s, BASE)
    for tag, (b, policy, k) in variants.items():
        g = transactions(b, s, policy)
        raw = transactions(a, s, policy)
        np.testing.assert_array_equal(g.signal, raw.signal)
        np.testing.assert_allclose(raw.stock, g.stock, rtol=1.0e-11, atol=1.0e-11)
        np.testing.assert_allclose(
            raw.used * k[a.days.searchsorted(g.signal)], g.used, atol=1.0e-10
        )
        # 各自现金随账户变化。只有信号和标的相同，才比较逐笔复利因子。
        same = (
            len(v) == len(g)
            and np.array_equal(g.signal, v.signal)
            and np.array_equal(g.code, v.code)
        )
        for basis, ref in [("own", raw), ("v4", v)]:
            if basis == "v4" and not same:
                continue
            dx = (np.log1p(g.account) - np.log1p(ref.account)).to_numpy()
            dx[np.abs(dx) < 1.0e-12] = 0
            order = np.argsort(-dx, kind="stable")
            rec = dict(
                start=s,
                tag=tag,
                reference=basis,
                n=len(g),
                higher=(dx > 0).sum(),
                lower=(dx < 0).sum(),
                log_edge=dx.sum(),
                relative=np.expm1(dx.sum()),
                top=dx.max(),
                first=int(g.signal.iloc[order[0]]),
                code=g.code.iloc[order[0]],
                mean_invested=g.used.mean(),
                mean_base=ref.used.mean(),
            )
            for j in (1, 2, 3, 5, 10):
                rec["less" + str(j)] = np.expm1(dx.sum() - dx[order[:j]].sum())
            years = g.sell.to_numpy() // 10000
            excluding = []
            for y in np.unique(years):
                event = dx[years == y]
                excluding.append(np.expm1(dx.sum() - event.sum()))
                annual.append(
                    dict(
                        start=s,
                        tag=tag,
                        reference=basis,
                        year=y,
                        edge=event.sum(),
                        n=len(event),
                        positive=(event > 0).sum(),
                        negative=(event < 0).sum(),
                        without=excluding[-1],
                    )
                )
            rec["least_ex_year"] = min(excluding)
            rows.append(rec)
            if basis == "v4" and s == MAIN:
                detail.append(
                    g.assign(tag=tag, base=ref.account, base_used=ref.used, log_edge=dx)
                )
    return rows, detail, annual


def rearrange(a, variants, s, draws=8192):
    """保持年份、分支、原本的 25/50 档和股票路径，只打乱同组仓位倍数。"""
    rows = []
    for tag, (b, rule, k) in variants.items():
        if tag in ("mature", "v4"):
            continue
        d = transactions(a, s, rule)
        w = k[a.days.searchsorted(d.signal)]
        r = d.account.to_numpy()
        pnl = np.log1p(r * w).sum()
        fixed = np.log1p(r).sum()
        for grouped in ("all", "year", "year_leg", "year_leg_budget"):
            rng = np.random.default_rng(SEED + s)
            groups = [np.zeros(len(r))] if grouped == "all" else [d.signal // 10000]
            if "leg" in grouped:
                groups.append(d.leg)
            if "budget" in grouped:
                groups.append(d.reserved)
            mapping = np.unique(np.stack(groups, axis=1), axis=0, return_inverse=True)[
                1
            ].ravel()
            score = np.zeros(draws)
            change = 0
            for key in np.unique(mapping):
                points = np.flatnonzero(mapping == key)
                change += int(np.ptp(w[points]) > 1.0e-10) * len(points)
                sort = np.argsort(rng.random((draws, len(points))), axis=1)
                score += np.log1p(w[points][sort] * r[points]).sum(axis=1)
            rows.append(
                dict(
                    start=s,
                    tag=tag,
                    groups=grouped,
                    n=len(d),
                    moved=change,
                    draws=draws,
                    observed=np.expm1(pnl - fixed),
                    tail=(np.sum(score >= pnl - 1e-10) + 1) / (draws + 1),
                    lo=np.expm1(np.quantile(score, 0.025) - fixed),
                    hi=np.expm1(np.quantile(score, 0.975) - fixed),
                    median=np.expm1(np.median(score) - fixed),
                )
            )
    return rows


def placebo(a, variants, s, draws=8192):
    # 只移动是否激活的日历位置，个股活跃程度本身仍在原信号日。无变化时应得到恒为 1 的尾部比例。
    v = transactions(a, s, BASE)
    t = a.days.searchsorted(v.signal)
    r = v.account.to_numpy()
    z = variants["active"][2][t]
    f = feedback(a)
    state = signal(a.days, f) > 0
    k = np.where(state[t], z, 1.0)
    np.testing.assert_array_equal(k, variants["D20"][2][t])
    target = np.log1p(r * k).sum()
    always = np.log1p(r * z).sum()
    base = np.log1p(r).sum()
    neutral = np.log1p(r * (1.0 + (z - 1) * state[t].mean())).sum()
    rows = []
    for grouping in ("all", "year"):
        rng = np.random.default_rng(SEED + s)
        score = np.zeros(draws)
        group = a.days // 10000 if grouping == "year" else np.zeros(len(a.days))
        for year in np.unique(group[t]):
            valid = np.flatnonzero((group == year) & (a.days >= s))
            mask = group[t] == year
            idx = t[mask] - valid[0]
            shifted = (idx + rng.integers(0, len(valid), size=(draws, 1))) % len(valid)
            factor = 1 + state[valid[shifted]] * (z[mask] - 1)
            score += np.log1p(factor * r[mask]).sum(axis=1)
        rows.append(
            dict(
                start=s,
                grouping=grouping,
                draws=draws,
                n=len(t),
                enabled=state[t].sum(),
                observed=np.expm1(target - base),
                active=np.expm1(always - base),
                uniform=np.expm1(neutral - base),
                tail=(np.sum(score >= target - 1e-10) + 1) / (draws + 1),
                median=np.expm1(np.median(score) - base),
                low=np.expm1(np.quantile(score, 0.025) - base),
                high=np.expm1(np.quantile(score, 0.975) - base),
            )
        )
    return rows


def evaluate():
    rows, detail, annual, shuffle, rotations = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        variants = scenarios(a)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            one, two, three = effects(a, variants, s)
            rows += one
            detail += two
            annual += three
            shuffle += rearrange(a, variants, s)
            rotations += placebo(a, variants, s)
    z = write("drivers", rows)
    write("drivers_year", annual)
    write("drivers_trades", pd.concat(detail, ignore_index=True))
    k = write("drivers_shuffle", shuffle)
    v = write("drivers_rotations", rotations)
    print(
        z[(z.start == MAIN) & (z.reference == "v4")][
            ["tag", "relative", "less1", "less3", "less5", "least_ex_year"]
        ]
        .round(4)
        .to_string(index=False)
    )
    print(
        k[(k.start == MAIN) & (k.groups == "year_leg_budget")][["tag", "tail"]]
        .round(4)
        .to_string(index=False)
    )
    print(
        v[(v.grouping == "year") & v.start.isin((MAIN, DIRECT))]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    evaluate()

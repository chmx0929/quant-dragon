"""延迟揭示的同日技术候选反馈。观测组合仅供统计，不录入账户分支的已平仓历史。"""

from __future__ import annotations

import numpy as np
import pandas as pd
from numba import njit

from research.regime_v4_20261219.panel import restore
from .config import STARTS, DIRECT, HERE, filehash, write, table
from .cohort import collect, HORIZON
from .breadth import all_atr, high_low, period_list
from .balance import plans as allocation, MAIN, ROUTES, exhaustive
from .guarded import History
from .exposure import scale, replay, use, stats
from .evaluate import intervals

PIN = "7da10dff2821871d743e8cdce61bc4782f36ffcf77bcac7a6f5430afd33270a8"
FOCUS = (
    "plain",
    "active",
    "d20",
    "d20half",
    "matched",
    "d20cut",
    "calm",
    "calm_only",
    "calm_half",
    "spread",
    "both",
    "d20def",
)
FIELDS = ("symmetric", "matched", "direct", "floor", "mark5", "mark12")
MODES = (
    "matched",
    "open",
    "tick",
    "direct",
    "late",
    "adverse",
    "miss",
    "locked",
    "strict_tick",
    "minute",
    "repair",
)


@njit(cache=True)
def peer_gains(ticks, leader, dates, mode):
    """独立还原对照组的买价、到期和追踪卖出，只使用每个机会随后 12 日内的收盘资料。"""
    gains = np.zeros(len(ticks))
    known = np.zeros(len(ticks), np.int32)
    for i in range(len(ticks)):
        e = ticks[i, 0]
        if not e[9] or not (0 < e[6] < e[0] < e[5] < 9999900) or e[7] <= 0:
            continue
        room = 9950 if leader[i] else 10000
        limit = min((int(e[0]) * room - 1) // 10000, int(e[5]) - 1)
        if limit < e[6] or not (e[6] <= e[1] <= e[5] and 0 < e[3] < limit):
            continue
        ok = mode == 0 or (
            e[12] and (mode == 1 or (mode == 2 and dates[i, 0] >= DIRECT))
        )
        pay = min(limit, e[2], e[1] if ok else e[2])
        cost = peak = pay * 0.01 * e[7]
        due = False
        last = 0.0
        for age in range(ticks.shape[1]):
            row = ticks[i, age]
            valid = 0 < row[6] < row[0] < row[5] < 9999900
            if (
                due
                and valid
                and (row[10] or (row[11] and row[1] == row[6]))
                and row[2] > row[6]
                and row[3] > 0
                and row[7] > 0
            ):
                proven = mode == 0 or (
                    row[12] and (mode == 1 or (mode == 2 and dates[i, age] >= DIRECT))
                )
                sold = (
                    row[6]
                    if row[1] <= row[6]
                    else max(row[6], row[3], row[1] if proven else row[3])
                )
                last = sold * 0.01 * row[7]
                known[i] = 1
                break
            last = row[8]
            if not np.isfinite(last) or last <= 0:
                raise ValueError("对照证券缺少盯市")
            peak = max(peak, last)
            due = (
                due
                or age + 1 >= (6 if leader[i] else 4)
                or (not leader[i] and last <= peak * (0.97 + 1.0e-11))
            )
        gains[i] = pay / limit * (last / cost - 1)
        if not known[i]:
            known[i] = 2
    return gains, known


def prepare(early):
    assert filehash(HERE / "FEEDBACK_PLAN.md") == PIN
    a = History(early)
    p = restore(early)
    t, j, lead, gate, first = collect(p, a.x)
    ok = (t + HORIZON < len(a.days)) & gate & ~first
    t, j, lead = t[ok], j[ok], lead[ok]
    atr = all_atr(p, t, j)
    z = np.empty((len(t), len(FIELDS)))
    known = np.empty(len(t))
    for block in range(0, len(t), 2048):
        sl = slice(block, block + 2048)
        dates = t[sl, None] + np.arange(1, HORIZON + 1)
        q = p.bars(dates, j[sl, None])
        for mode in range(4):
            z[sl, mode], status = peer_gains(q, lead[sl], a.days[dates], mode)
            if mode == 0:
                known[sl] = status
        for slot, day in ((4, 5), (5, 12)):
            # 这只是观察指标。不假设拿到信号日收盘价后还能按该价格交易。
            z[sl, slot] = q[:, day - 1, 8] / p.arrays["mark"][t[sl], j[sl]] - 1
    assert np.isfinite(z).all()
    table_data = {}
    for slot, name in enumerate(FIELDS):
        for i, n, upper, lower in high_low(t, atr, z[:, slot]):
            if slot == 0:
                at = known[(t == i) & np.isfinite(atr)]
                table_data[i] = dict(
                    signal=int(a.days[i]),
                    day=int(a.days[i + HORIZON]),
                    count=n,
                    bought=int((at > 0).sum()),
                    marked=int((at == 2).sum()),
                )
            table_data[i][name] = upper - lower
    f = pd.DataFrame(list(table_data.values()))
    previous = table("style_reveal")
    previous = previous[previous.day.between(a.days[0], a.days[-1])]
    np.testing.assert_array_equal(previous.signal, f.signal)
    np.testing.assert_allclose(previous.peer, f.symmetric, rtol=1e-10, atol=1e-11)
    return f


def signal(days, raw, source="symmetric", n=20, delay=0, fresh=False):
    if fresh:
        raw = raw[raw.signal >= days[0]]
    assert n > 0 and delay >= 0 and raw.day.is_monotonic_increasing
    avg = raw.set_index("day")[source].rolling(n).mean()
    return avg.reindex(days, method="ffill").shift(delay).to_numpy()


def feedback(a):
    f = table("peer_states")
    f = f[f.day.between(a.days[0], a.days[-1])].copy()
    np.testing.assert_array_equal(
        a.days.searchsorted(f.signal) + HORIZON, a.days.searchsorted(f.day)
    )
    return f


def predictive(a, early):
    f = feedback(a)
    rows = []
    for measure in FIELDS:
        for n in (10, 20, 40):
            v = signal(a.days, f, measure, n)
            now = v[a.days.searchsorted(f.signal)]
            for period, lo, hi in period_list(early):
                ok = (f.signal >= lo) & (f.day < hi) & np.isfinite(now)
                result = f[ok].symmetric.to_numpy()
                positive = now[ok] > 0
                pos = result[positive]
                neg = result[~positive]
                rows.append(
                    dict(
                        period=period,
                        source=measure,
                        window=n,
                        n=len(pos) + len(neg),
                        active=len(pos),
                        passive=len(neg),
                        high=pos.mean() if len(pos) else np.nan,
                        low=neg.mean() if len(neg) else np.nan,
                        accuracy=(positive == (result > 0)).mean()
                        if len(result)
                        else np.nan,
                        always_on=(result > 0).mean() if len(result) else np.nan,
                        corr=np.corrcoef(now[ok], result)[0, 1]
                        if len(result) > 1
                        else np.nan,
                    )
                )
    return rows


def plans(a):
    assert filehash(HERE / "FEEDBACK_PLAN.md") == PIN
    defaults, meta = allocation(a)
    f = feedback(a)
    v = signal(a.days, f)
    on = v > 0
    z = meta.stock.to_numpy()
    risk = meta.vol.to_numpy()
    calm = risk <= 1.0

    def by(condition, w=z, off=1.0):
        return np.where(condition, w, off)

    half = (z + 1.0) * 0.5
    reduced = np.minimum(z, 1.0)
    m = table("style_market")
    broad = m[m.day.between(a.days[0], a.days[-1])].spread.rolling(20).mean().to_numpy()
    options = {
        "plain": defaults["plain"],
        "active": z,
        "d20": by(on),
        "d20half": by(on, half),
        "d20hard": by(on, np.clip(z, 0.75, 1.25)),
        "d20cut": by(on, reduced),
        "d20def": by(on, by(calm, z, reduced)),
        "d20cap": by(on, by(calm, z, 1.0)),
        "calm": by(calm, z, reduced),
        "calm_only": by(calm),
        "calm_half": by(calm, half, np.minimum(half, 1.0)),
        "spread": by(broad > 0),
        "both": by((broad > 0) & on),
        "reverse": by(v <= 0),
        "no_cut": by(on, np.maximum(z, 1.0)),
        "skip": by(on & (z > 1.0), 1.25, 1.0),
        "steady": by(on, defaults["balance"]),
        "above": by(on, 1.1, 0.9),
    }
    for col in FIELDS[1:]:
        options[col] = by(signal(a.days, f, col) > 0)
    for lag in (1, 5, 10, 20, 40):
        options[f"delay{lag}"] = by(signal(a.days, f, delay=lag) > 0)
    for n in (5, 10, 15, 25, 30, 40, 50, 60):
        state = signal(a.days, f, n=n) > 0
        options[f"window{n}"] = by(state)
        options[f"half{n}"] = by(state, half)
    for cap in (0.75, 1.25, 1.5, 1.75, 2.0):
        options[f"calm{cap}"] = by(risk <= cap, z, reduced)
        options[f"calm_only{cap}"] = by(risk <= cap)
    return {name: scale(value) for name, value in options.items()}, meta.assign(
        peer=v, spread=broad
    )


def evaluate():
    results, years, inputs, deals, pred = [], [], [], [], []
    for early in (False, True):
        a = History(early)
        weights, meta = plans(a)
        pred += predictive(a, early)
        pos = (a.p[:, 0] != 0) & (a.days >= 20110101)
        frame = meta.loc[pos, ["day", "atr14", "vol", "peer", "spread"]].copy()
        frame["code"] = a.x.stocks[abs(a.p[pos, 0]).astype(int)]
        for name in FOCUS:
            frame[name] = weights[name][pos]
        inputs.append(frame)
        for s in STARTS[-1:] if early else STARTS[:-1]:
            source = feedback(a)
            mask = signal(a.days, source[source.signal >= s]) > 0
            fresh = scale(np.where(mask, meta.stock.to_numpy(), 1.0))
            for route, rule in ROUTES.items():
                b = a.frame(s, rule)
                for name, w in {**weights, "cold": fresh}.items():
                    focus = name in FOCUS
                    for mode in MODES if focus else ("matched",):
                        confirm = (
                            focus
                            and mode == "matched"
                            and s in (MAIN, DIRECT, 20110101)
                        )
                        f, tr, extra = exhaustive(a, w, route, s, mode, confirm)
                        rec = dict(start=s, path=route, allocation=name, mode=mode)
                        if mode == "matched":
                            np.testing.assert_allclose(
                                b.gain, f.gain, rtol=1e-10, atol=1e-11
                            )
                            mult = use(f).mean() / use(b).mean()
                            fixed = replay(a, s, rule, np.full(len(w), mult))
                            extra.update(
                                constant=mult * 0.5,
                                same_dd=fixed.drawdown.max(),
                                same_gain=fixed.nav.iloc[-1] - 1.0,
                                vs_same=f.nav.iloc[-1] / fixed.nav.iloc[-1] - 1,
                                modified=int(
                                    ((f.fraction - b.fraction).abs() > 1e-10).sum()
                                ),
                            )
                        if confirm:
                            years.extend(dict(**rec, **r) for r in intervals(f))
                            deals.extend(dict(**rec, **r) for r in tr)
                        results.append(dict(**rec, **stats(f), **extra))
    write("feedback_year", years)
    write("feedback_trades", deals)
    write("feedback_inputs", pd.concat(inputs, ignore_index=True))
    write("feedback_forecast", pred)
    u = write("feedback", results)
    print(
        u[
            (u.start == MAIN)
            & (u["mode"] == "matched")
            & u.allocation.isin(FOCUS)
            & (u.path == "v4")
        ][
            [
                "allocation",
                "gain",
                "dd",
                "worst_dd",
                "mean_weight",
                "vs_same",
                "modified",
            ]
        ]
        .round(4)
        .to_string(index=False)
    )


if __name__ == "__main__":
    write("peer_states", pd.concat([prepare(True), prepare(False)], ignore_index=True))
    evaluate()

"""逐信号复算占位效应和漏单时序。封存规则及附加试验见 CLOCK.md。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .engine import MODES, SID, HOLD, NORMAL, LOW, simulate
from .nested import fixed
from .revisit import full_book
from .validation import ASSUME, persist, edge, window
from .mechanism import SLICES
from .opportunities import isolated
from .proof import account


def count_recent(p):
    # T 收盘之前的五个信号日，不关心当时是否已有持仓。
    rows = pd.Series(p[:, SID] != 0, dtype=int)
    return rows.shift().rolling(5).sum().fillna(0).to_numpy(int)


def standalone(x, p, mode):
    start = 20200101
    m = MODES.index(mode)
    actual = simulate(x, p, start, mode=mode)
    trial = np.zeros_like(p)
    selected = 0
    recency = count_recent(p)
    for t in np.flatnonzero((p[:, SID] != 0) & (x.days >= start)):
        if t + 1 >= len(x.days):
            continue
        day = x.days[t]
        order = actual.loc[day]
        occupied = bool(order.held)
        assert occupied != bool(order.order)
        trial[t] = p[t]
        bought, sold, rate, stock, end = isolated(x, trial, t, m)
        trial[t] = 0
        ident = abs(int(p[t, SID]))
        src, j = x.bars.index[ident]
        assert x.bars.sessions[src] == day
        buy = x.bars.values[src + 1, j]
        if not occupied:
            assert bool(actual.loc[x.days[t + 1], "bought"]) == bought
            selected += int(sold)
        documented = (
            mode == "matched" or mode == "direct_only" and x.days[t + 1] >= 20250116
        )
        exit_t = int(x.days.searchsorted(end)) if sold else None
        check_end = mode == "matched" or mode == "direct_only" and end >= 20250116
        exit_proof = (
            bool(x.bars.values[src + exit_t - t, j, 12] and check_end) if sold else None
        )
        yield dict(
            mode=mode,
            day=day,
            symbol=x.stocks[ident],
            branch=2903 if p[t, SID] > 0 else 1277,
            occupied=occupied,
            prior5=recency[t],
            bought=bought,
            closed=sold,
            win=int(stock > 1e-11) if sold else None,
            raw=stock if sold else None,
            account_half=rate,
            exit=end if sold else None,
            open_evidence=bool(documented and buy[12]) if bought else None,
            sell_evidence=exit_proof,
        )
    assert selected == actual.sold.sum()


def waiting(x, p, start, mode, omit=-1, stop=20261231):
    """以第一笔尚未处理的未成交为界重放。禁止日从已知没有买入的当天收盘开始。"""
    plan = p.copy()
    lo = x.days.searchsorted(start)
    last = -1
    suppressed = 0
    while True:
        f = simulate(x, plan, start, end=stop, mode=mode, omit=omit)
        orders = f.order.to_numpy()[:-1] > 0
        missed = orders & (f.bought.to_numpy()[1:] == 0)
        time = np.flatnonzero(missed) + lo
        next_times = time[time > last]
        if not len(next_times):
            for t in time:
                end = min(len(f) + lo, t + 1 + int(p[t, HOLD]))
                assert (plan[t + 1 : end, SID] == 0).all()
            return f, plan, suppressed
        t = int(next_times[0])
        assert t > last and t + 1 < len(f) + lo and p[t, SID] != 0
        span = slice(t + 1, t + 1 + int(p[t, HOLD]))
        suppressed += np.count_nonzero(plan[span, SID])
        plan[span, SID] = 0
        last = t


def switch(x, p, start, mode, ref):
    daily = simulate(x, p, start, mode=mode)
    pause, plan, blocked = waiting(x, p, start, mode)
    if start == 20200101 and mode in ASSUME:
        actual, _, _, _ = account(x, plan, start, mode)
        np.testing.assert_allclose(actual.nav, pause.nav, atol=1e-10, rtol=0)
        for end in (20211231, 20231231, 20250515):
            prefix, _, _ = waiting(x, p, start, mode, stop=end)
            np.testing.assert_array_equal(prefix.nav, pause.nav.loc[:end])
    q = p.copy()
    crowded = count_recent(p) > 0
    q[crowded, NORMAL] *= 0.5
    q[crowded, LOW] *= 0.5
    # 先独立算本日影子 v4 收盘是否有仓。新委托只用该行的已知状态。
    neutral = p.copy()
    indices = x.days.searchsorted(ref.index[ref.held > 0])
    neutral[indices, SID] = 0
    return [
        ("", daily, 0),
        ("_wait", pause, blocked),
        ("_busy", simulate(x, q, start, mode=mode), 0),
        ("_shadow", simulate(x, neutral, start, mode=mode), 0),
    ]


def cancellation(x, p, start, mode, ref, code):
    observed = simulate(x, p, start, mode=mode)
    origin = set(observed.index[observed.bought > 0])
    scheduled = set(ref.index[ref.bought > 0])
    for day in sorted(scheduled | origin):
        t = x.days.searchsorted(day)
        for name in ("resume", "delay_once"):
            plan = p
            if name == "delay_once" and day in origin:
                # 额外等待只针对当前模拟漏单。其余未成交仍沿用线上做法。
                plan = p.copy()
                plan[t : t + int(p[t - 1, HOLD]), SID] = 0
            changed = simulate(x, plan, start, mode=mode, omit=t)
            visits = set(changed.index[changed.bought > 0])
            assert day not in visits
            gap = observed.nav.iloc[-1] - changed.nav.iloc[-1]
            yield dict(
                code=code,
                mode=mode,
                day=day,
                scenario=name,
                hit=day in origin,
                gained=len(visits - origin),
                lost_other=len((origin - visits) - {day}),
                lost_return=gap,
                **window(changed),
            )


def main():
    b = full_book()
    x = b.x
    items = []
    cohorts = []
    omissions = []
    for mode in (*ASSUME, "adverse"):
        cohorts.extend(standalone(x, b.base, mode))
        for lo, period in SLICES.items():
            ref = simulate(x, b.base, lo, mode=mode)
            for key in ("V4", "L50H"):
                p = b.plan(fixed()[key])
                for variant, f, n in switch(x, p, lo, mode, ref):
                    if variant == "_shadow" and key == "V4":
                        np.testing.assert_array_equal(ref.nav, f.nav)
                        continue
                    items.append(
                        dict(
                            code=key + variant,
                            period=period,
                            mode=mode,
                            suppressed=n,
                            **window(f),
                        )
                    )
                if lo == 20200101 and mode in ASSUME:
                    omissions.extend(cancellation(x, p, lo, mode, ref, key))
    z = persist("occupancy", cohorts)
    assert z[z.closed].win.sum() == (z.loc[z.closed, "raw"] > 1e-11).sum()
    t = persist("waiting", edge(pd.DataFrame(items), ["period", "mode"]))
    persist("shock", omissions)
    print(
        z[z.closed]
        .groupby(["mode", "occupied"])
        .agg(n=("raw", "size"), win=("win", "mean"), r=("raw", "mean"))
    )
    print(
        t.query("period=='standard' and mode=='matched'")[
            ["code", "n", "w", "gain", "dd", "diff_score"]
        ]
    )


if __name__ == "__main__":
    main()

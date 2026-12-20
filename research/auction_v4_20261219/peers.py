"""用信号日原首名与未入选的股票分别检查新报价的方向，按日聚合。"""

import numpy as np
from numba import njit

from research.regime_v4_20261219.panel import restore
from .config import read, write, states, base
from .cohort import collect, HORIZON, outcomes, MODIFY, means
from .account import pay, price, sell, simulate
from .study import cooling

NAMES = ("v4", "full_buy", "half_buy", "sell25", "full", "half", "mature", "all_bid")


@njit(cache=True)
def values(q, leader, cold, calm, targets):
    ans = np.zeros((len(q), len(targets), 6))
    for i in range(len(q)):
        e = q[i, 0]
        if not (e[9] and 0 < e[6] < e[0] < e[5] < 9999900 and e[7] > 0):
            continue
        cap = -50 if leader[i] else 0
        bid, a = pay(e[0], e[1], e[2], e[3], e[5], e[6], cap, True, 0, 0)
        alt, b = pay(e[0], e[1], e[2], e[3], e[5], e[6], cap - 50, True, 0, 0)
        if a <= 0:
            continue
        for k in range(len(targets)):
            w = targets[k, 0] if cold[i] else 0.0
            active = targets[k, 1] > 0
            n1 = (1.0 - w) / bid
            n2 = w / alt if b > 0 else 0.0
            qty = n1 + n2
            if qty == 0:
                continue
            spent = n1 * a + n2 * b
            cost = mark = peak = spent / qty * 0.01 * e[7]
            due = False
            change = False
            wait = 0
            ans[i, k, 1] = 1.0
            for h in range(q.shape[1]):
                day = q[i, h]
                if due:
                    if 0 < day[6] < day[0] < day[5] < 9999900:
                        ask = price(
                            1 if change else 0,
                            25,
                            2,
                            0,
                            wait,
                            cost,
                            mark,
                            day[0],
                            day[6],
                            day[5],
                        )
                        amt = sell(day, ask, True, 0, 0, False)
                        if amt > 0:
                            mark = amt * 0.01 * day[7]
                            ans[i, k, 2] = 1.0
                            break
                    wait += 1
                mark = day[8]
                if not np.isfinite(mark) or mark <= 0:
                    raise ValueError("缺失盯市")
                peak = max(peak, mark)
                if not due and (
                    h + 1 >= (6 if leader[i] else 4)
                    or (not leader[i] and mark <= peak * (0.97 + 1e-11))
                ):
                    due = True
                    change = (
                        active
                        and calm[i, h]
                        and (targets[k, 1] == 1 or h + 1 >= (6 if leader[i] else 4))
                    )
            ans[i, k, 0] = spent * (mark / cost - 1.0)
            ans[i, k, 3] = wait
            ans[i, k, 4] = int(change)
            ans[i, k, 5] = int(cold[i] and b == 0)
    return ans


def evaluate(early):
    x = read(early)
    p = restore(early)
    t, j, lead, gate, first = collect(p, x)
    through = int(np.searchsorted(t, len(x.days) - HORIZON))
    t, j, lead, gate, first = [q[:through] for q in (t, j, lead, gate, first)]
    cool = cooling(x.frame["count"])
    calm = states(x)[:, 14] < 0
    y = np.empty((through, len(NAMES), 6))
    actions = np.array(
        [[0, 0], [1, 0], [0.5, 0], [0, 1], [1, 1], [0.5, 1], [0.5, 2], [1, 2]]
    )
    for q in range(0, through, 4096):
        sl = slice(q, min(through, q + 4096))
        idx = t[sl, None] + np.arange(1, HORIZON + 1)
        ticks = p.bars(idx, j[sl, None])
        y[sl] = values(ticks, lead[sl], cool[t[sl]], calm[idx], actions)
        z, n = outcomes(ticks, lead[sl], MODIFY[:1])
        assert not n
        np.testing.assert_allclose(z[:, 0, :3], y[sl, 0, :3], rtol=1e-11, atol=1e-11)
    assert np.array_equal(
        t[first & gate],
        np.flatnonzero((x.days >= 20110101) & (base(x)[:, 0] != 0))[
            : (first & gate).sum()
        ],
    )
    periods = (
        [("early", 20110101, 20170101)]
        if early
        else [
            ("dev", 20170101, 20240101),
            ("main", 20200101, 20270101),
            ("recent", 20240101, 20270101),
            ("direct", 20250116, 20270101),
        ]
    )
    rows = []
    for label, lo, hi in periods:
        # 高低边界均约束交易事件，避免把 2024 年的结果带入开发段。
        period = (x.days[t] >= lo) & (x.days[t + HORIZON] < hi)
        issued = (
            simulate(x, start=lo, end=hi - 1)
            .order.reindex(x.days, fill_value=0)
            .to_numpy()[t]
            == 1
        )
        for group, pool in (
            ("top", first & gate),
            ("idle", first & gate & issued),
            ("busy", first & gate & ~issued),
            ("gate", ~first & gate),
            ("free", ~first & ~gate),
            ("closed_first", first & ~gate),
        ):
            for name, leg in (
                ("both", np.ones(len(t), bool)),
                ("A", lead),
                ("B", ~lead),
            ):
                ok = period & pool & leg
                days = t[ok]
                if not len(days):
                    continue
                for k, tag in enumerate(NAMES):
                    profit = y[ok, k, 0]
                    diff = profit - y[ok, 0, 0]
                    delta = means(days, diff)
                    active = np.abs(diff) > 1e-9
                    rows.append(
                        dict(
                            period=label,
                            group=group,
                            branch=name,
                            tag=tag,
                            n=len(days),
                            days=len(delta),
                            pnl=means(days, profit).mean(),
                            edge=delta.mean(),
                            median=np.median(delta),
                            up=int((delta > 1e-10).sum()),
                            down=int((delta < -1e-10).sum()),
                            changed=active.sum(),
                            delays=int(y[ok, k, 3].sum()),
                            repriced=int(y[ok, k, 4].sum()),
                            no_second=int(y[ok, k, 5].sum()),
                            bought=int(y[ok, k, 1].sum()),
                            open=int((y[ok, k, 1] - y[ok, k, 2]).sum()),
                        )
                    )
    return rows


if __name__ == "__main__":
    tab = write("peer_evidence", evaluate(False) + evaluate(True))
    print(
        (
            tab[tab.branch == "both"].pivot(
                index=["period", "group"], columns="tag", values="edge"
            )
            * 10000
        )
        .round(1)
        .to_string()
    )

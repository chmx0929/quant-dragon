"""独立机会的持仓退出反证。日收益只比较同一批信号和相同入场，同日按一个统计单位。"""

import numpy as np
from numba import njit

from research.regime_v4_20261219.panel import restore
from .account import pay, sell
from .breadth import period_list
from .cohort import HORIZON, collect, means
from .config import write
from .feedback import peer_gains
from .guarded import History, BASE

KEYS = ("v4", "lead5", "rho", "lag2", "weak", "lag", "lead4", "lead6", "lead3", "both")


@njit(cache=True)
def outcomes(q, leader, feature):
    result = np.zeros((len(q), 10, 4))
    for i in range(len(q)):
        e = q[i, 0]
        if not (e[9] and 0 < e[6] < e[0] < e[5] < 9999900 and e[7] > 0):
            continue
        bid, px = pay(
            e[0], e[1], e[2], e[3], e[5], e[6], -50 if leader[i] else 0, True, 0, 0
        )
        if not px:
            continue
        cost = px * 0.01 * e[7]
        for k in range(10):
            mark = peak = cost
            due = False
            result[i, k, 1] = 1
            for age in range(1, HORIZON + 1):
                v = q[i, age - 1]
                if due and 0 < v[6] < v[0] < v[5] < 9999900:
                    exit_px = sell(v, v[6], True, 0, 0, False)
                    if exit_px:
                        mark = exit_px * 0.01 * v[7]
                        result[i, k, 2] = 1
                        break
                mark = v[8]
                if not np.isfinite(mark) or mark <= 0:
                    raise ValueError("缺少盯市")
                peak = max(peak, mark)
                if due:
                    continue
                if age >= (6 if leader[i] else 4) or (
                    not leader[i] and mark <= peak * (0.97 + 1.0e-11)
                ):
                    due = True
                    continue
                if not k or not v[1]:
                    continue
                today, rho, peer, breadth = feature[i, age - 1]
                if not np.isfinite(peer) or not np.isfinite(breadth):
                    continue
                jump = age >= 2 and not leader[i] and today > peer + 5
                detached = leader[i] and rho < 0.5
                selected = (
                    False,
                    jump,
                    detached,
                    today < peer - 2,
                    peer < 0 or breadth < 0.5,
                    today < peer,
                    age >= 2 and not leader[i] and today > peer + 4,
                    age >= 2 and not leader[i] and today > peer + 6,
                    age >= 2 and not leader[i] and today > peer + 3,
                    jump or detached,
                )[k]
                if selected:
                    due = True
                    result[i, k, 3] = age
            result[i, k, 0] = px / bid * (mark / cost - 1)
    return result


def evaluate(early):
    p = restore(early)
    a = History(early)
    t, j, lead, gate, first = collect(p, a.x)
    valid = t + HORIZON < len(a.days)
    t, j, lead, gate, first = [x[valid] for x in (t, j, lead, gate, first)]
    values = np.zeros((len(t), len(KEYS), 4))
    for start in range(0, len(t), 2048):
        block = slice(start, start + 2048)
        idx = t[block, None] + np.arange(1, HORIZON + 1)
        ticks = p.bars(idx, j[block, None])
        features = p.f[idx, j[block, None]][:, :, [0, 25, 28, 33]].astype(float)
        y = outcomes(ticks, lead[block], features)
        v, status = peer_gains(ticks, lead[block], a.days[idx], 0)
        np.testing.assert_allclose(y[:, 0, 0], v, atol=1e-10)
        np.testing.assert_array_equal(y[:, 0, 1], status > 0)
        np.testing.assert_array_equal(y[:, 0, 2], status == 1)
        values[block] = y
    rows = []
    for period, lo, hi in period_list(early):
        ok = (a.days[t] >= lo) & (a.days[t + HORIZON] < hi)
        idle = (
            a.frame(lo, BASE, stop=hi).order.reindex(a.days, fill_value=0).to_numpy()[t]
            > 0
        )
        for group, flag in (
            ("idle", first & gate & idle),
            ("busy", first & gate & ~idle),
            ("gate", ~first & gate),
            ("closed", ~gate & ~first),
            ("all", np.ones(len(ok), bool)),
        ):
            for k, name in enumerate(KEYS[1:], 1):
                pool = ok & flag & (values[:, k, 3] > 0)
                if not pool.any():
                    continue
                reference = values[pool, 0, 0]
                changed = values[pool, k, 0]
                effect = means(t[pool], changed - reference)
                rows.append(
                    dict(
                        period=period,
                        group=group,
                        action=name,
                        n=len(reference),
                        days=len(effect),
                        up=(effect > 1e-10).sum(),
                        down=(effect < -1e-10).sum(),
                        edge=effect.mean(),
                        median=np.median(effect),
                        win_delta=means(
                            t[pool],
                            (changed > 1.0e-10).astype(float) - (reference > 1.0e-10),
                        ).mean(),
                        avg_gain=means(t[pool], changed).mean(),
                        open=(1 - values[pool, k, 2]).sum(),
                    )
                )
    return rows


if __name__ == "__main__":
    z = write("exit_peers", evaluate(False) + evaluate(True))
    print(
        (
            z[
                (z.period == "main") & z.action.isin(("lead5", "rho", "lead4", "lead6"))
            ].pivot(index="action", columns="group", values="edge")
            * 1e4
        ).round(1)
    )

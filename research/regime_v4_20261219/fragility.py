"""成交证据边界。穿价与漏单均为事后压力假设，不参与收盘发单。"""

from __future__ import annotations
from math import comb
import numpy as np
import pandas as pd
from numba import njit, prange
from .engine import SID, simulate, run, metrics
from .execution import walk
from .mechanism import SLICES
from .nested import fixed
from .revisit import full_book
from .validation import ASSUME, persist, edge


@njit(parallel=True, cache=True)
def evaluate_masks(days, quotes, plan, lo, targets):
    n = 1 << len(targets)
    a = np.empty((n, 5), np.float64)
    for mask in prange(n):
        schedule = plan.copy()
        count = 0
        for i in range(len(targets)):
            if (mask >> i) & 1:
                count += 1
                # 仅取消该晨的买入，时序与 omit 相同。不得把已买持仓抹掉。
                schedule[targets[i] - 1, SID] = 0
        result = run(days, quotes, schedule, lo, len(days), 0, 0.0, False)
        a[mask, 0] = count
        a[mask, 1] = result[0]
        a[mask, 2] = result[1]
        a[mask, 3] = result[2]
        a[mask, 4] = result[3]
    return a


def threshold(means, base):
    """在 [0,1] 找等概率、独立单边漏单下，期望期末净值优势初次消失的位置。"""
    n = len(means) - 1

    def delta(prob):
        return sum(
            comb(n, i) * (prob**i) * ((1 - prob) ** (n - i)) * (v - base)
            for i, v in enumerate(means)
        )

    if delta(0) <= 0:
        return 0.0
    # 先扫出第一个过零区间。不能把独立概率假设当作真实漏单率。
    grid = np.linspace(0.0, 1.0, 1001)
    for prev, p in zip(grid, grid[1:]):
        if delta(p) <= 0:
            for i in range(50):
                mid = (prev + p) / 2
                if delta(mid) > 0:
                    prev = mid
                else:
                    p = mid
            return p
    return np.nan


def failures(x, b, period, lo):
    base = simulate(x, b.base, lo)
    p = b.plan(fixed()["L50H"])
    f = simulate(x, p, lo)
    exact = (
        (f.bought > 0) & (base.bought > 0) & (base.id == f.id) & (f.paid < base.paid)
    )
    targets = x.days.searchsorted(f.index[exact])
    n = len(targets)
    assert n <= 16 and n > 0
    outcomes = evaluate_masks(x.days, x.bars, p, x.days.searchsorted(lo), targets)
    assert np.isfinite(outcomes).all() and abs(outcomes[0, 1] - f.nav.iloc[-1]) < 1e-10
    for i, day in enumerate(targets):
        single = simulate(x, p, start=lo, omit=day)
        expected = metrics(single)
        np.testing.assert_allclose(
            outcomes[1 << i, 1:],
            [single.nav.iloc[-1], expected["dd"], expected["n"], expected["w"]],
            atol=1e-10,
            rtol=0,
        )
    standard = base.nav.iloc[-1]
    by_count = []
    for k in range(n + 1):
        part = outcomes[outcomes[:, 0] == k]
        assert len(part) == comb(n, k)
        by_count.append(
            dict(
                period=period,
                targets=n,
                missed=k,
                masks=len(part),
                base=standard,
                mean=part[:, 1].mean(),
                worst=part[:, 1].min(),
                best=part[:, 1].max(),
                worst_dd=part[:, 2].max(),
                higher=int((part[:, 1] > standard + 1e-10).sum()),
            )
        )
    probs = []
    root = threshold([a["mean"] for a in by_count], standard)
    for prob in (0.0, 0.005, 0.01, 0.02, 0.025, 0.03, 0.05, 0.10, 0.20):
        weights = prob ** outcomes[:, 0] * (1 - prob) ** (n - outcomes[:, 0])
        assert abs(weights.sum() - 1.0) < 1e-10
        probs.append(
            dict(
                period=period,
                p=prob,
                break_even=root,
                base=standard,
                targets=n,
                delta=weights @ (outcomes[:, 1] - standard),
                log_delta=weights @ np.log(outcomes[:, 1] / standard),
                probability_ahead=weights @ (outcomes[:, 1] > standard + 1e-10),
            )
        )
    details = []
    if period == "direct":
        for mask, r in enumerate(outcomes):
            omitted = [str(x.days[t]) for k, t in enumerate(targets) if mask & (1 << k)]
            details.append(
                dict(
                    dates="|".join(omitted),
                    mask=mask,
                    missed=int(r[0]),
                    n=int(r[3]),
                    w=int(r[4]),
                    gain=r[1] - 1,
                    dd=r[2],
                    diff_gain=r[1] - standard,
                )
            )
    return by_count, probs, details


def main():
    b = full_book()
    x = b.x
    masks = []
    probs = []
    details = []
    rows = []
    for lo, name in SLICES.items():
        for mode in ASSUME:
            for code in ("V4", "L50", "H12", "L50H"):
                plan = b.plan(fixed()[code])
                for bp in (0, 5, 10, 20, 30, 50):
                    f = walk(x, plan, lo, mode, clearance_bp=bp)
                    if not bp:
                        np.testing.assert_allclose(
                            f.nav,
                            simulate(x, plan, lo, mode=mode).nav,
                            atol=1e-10,
                            rtol=0,
                        )
                    d = metrics(f)
                    d.pop("veto")
                    rows.append(dict(code=code, period=name, mode=mode, bp=bp, **d))
        a, z, d = failures(x, b, name, lo)
        masks.extend(a)
        probs.extend(z)
        details.extend(d)
        print(name, z[0]["targets"], z[0]["break_even"], flush=True)
    persist("miss_combinations", masks)
    persist("miss_probability", probs)
    persist("miss_detail", details)
    c = persist(
        "relative_clearance", edge(pd.DataFrame(rows), ["period", "mode", "bp"])
    )
    print(
        c.query("code=='L50H' and mode=='matched'")
        .pivot(index="period", columns="bp", values="diff_gain")
        .round(4)
    )


if __name__ == "__main__":
    main()

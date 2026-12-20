"""枚举可达卖出失败。已失败后新出现的下一个卖出日也在范围内。"""

from __future__ import annotations

from time import monotonic

import numpy as np
import pandas as pd

from . import batch, catalog, challenge, graded, inputs, ledger, oracle, stress
from . import engine as e
from . import rules as r


def paths(data, policy):
    """无回款的卖出日再加一次拒卖不会改变后续状态。同理无买款发生的日期。"""
    lo = data.lo()
    g = e.run(data, policy)[1]
    buys = np.flatnonzero(g.used > 0) + lo
    sells = np.flatnonzero(g.release > 0) + lo
    ev = e.faults(data.t)

    def outcomes(orders):
        ev.fill(0)
        for i, j in orders:
            ev[i, j] = -1
        return e.run(data, policy, shock=ev)[1]

    twos = []
    three = []
    mixed = []
    for i in buys:
        b = outcomes([(i, 0)])
        assert b.used.iloc[i - lo] == 0
        mixed.extend((i, j) for j in np.flatnonzero(b.release > 0) + lo if j >= i)
    for i in sells:
        s = outcomes([(i, 1)])
        assert s.release.iloc[i - lo] == 0
        mixed.extend((j, i) for j in np.flatnonzero(s.used > 0) + lo if j > i)
        for j in np.flatnonzero(s.release > 0) + lo:
            if j <= i:
                continue
            twos.append((i, j))
            change = outcomes([(i, 1), (j, 1)])
            assert change.release.iloc[j - lo] == 0
            new = np.flatnonzero(change.release.to_numpy()[j - lo + 1 :] > 0) + j + 1
            if len(new):
                three.append(
                    np.column_stack((np.full_like(new, i), np.full_like(new, j), new))
                )
    assert len(mixed) == len(set(mixed))
    cases = [
        ("sell1", sells[:, None], (1,)),
        ("sell2", np.asarray(twos), (1, 1)),
        ("sell3", np.concatenate(three), (1, 1, 1)),
        ("mixed", np.asarray(mixed), (0, 1)),
    ]
    for name, idx, cols in cases:
        actions = np.full((len(idx), len(cols), 3), -1, np.int32)
        actions[:, :, 0] = idx
        actions[:, :, 1] = cols
        yield name, actions


def stress_one(data, k, p, raw):
    probes = []
    proofs = []
    reports = []
    for case, actions in paths(data, p):
        out = batch.shocks(data, p, actions)
        minimum = out.gain.idxmin()
        worst = out.dd.idxmax()
        ref = dict(tag=k, kind=case)
        probes.append(
            dict(
                **ref,
                n=len(out),
                gain_min=out.gain.min(),
                gain_p05=out.gain.quantile(0.05),
                gain_mid=out.gain.median(),
                dd_max=out.dd.max(),
                dd_p95=out.dd.quantile(0.95),
                min_win=out.win.min(),
                min_sr=out.sharpe.min(),
            )
        )
        for kind, sid in (("gain", minimum), ("dd", worst)):
            shock = e.faults(data.t)
            item = actions[sid]
            shock[item[:, 0], item[:, 1]] = item[:, 2]
            days = data.days[item[:, 0]]
            val, d, b, lots = e.run(data, p, shock=shock)
            np.testing.assert_allclose(
                val.to_numpy(), out.loc[sid].to_numpy(), atol=1e-10
            )
            ledger.validate(
                data, val, ledger.record(d), b, lots, ledger.trades(data, d, lots)
            )
            tested = oracle.verify(data, p, raw, shock=shock)
            for i, j, _ in item:
                assert d.loc[data.days[i], "used" if j == 0 else "release"] == 0
            proofs.append(
                dict(**ref, measure=kind, dates=" ".join(map(str, days)), **tested)
            )
            for day in days:
                row = d.loc[day]
                reports.append(
                    dict(
                        **ref,
                        measure=kind,
                        day=day,
                        nav=row.nav,
                        cash=row.cash,
                        reserved=row.reserved,
                        held=row.held,
                        failed=row.fails,
                        used=row.used,
                        release=row.release,
                        trial=" ".join(map(str, days)),
                        cumulative=val.gain,
                        drawdown=val.dd,
                    )
                )
    return probes, proofs, reports


def run(data, raw):
    inputs.check()
    start = monotonic()
    fixed = catalog.from_archive(("H0", "H10"))
    extras = graded.models(data)
    plans = {
        **r.OLD,
        **fixed,
        **{k: p for k, p in challenge.focus().items() if k in ("U80", "T30")},
        **extras,
    }
    counts = []
    checked = []
    rows = []
    orders = []
    for k, p in plans.items():
        a, b, d = stress_one(data, k, p, raw)
        counts.extend(a)
        checked.extend(b)
        rows.extend(d)
        if k in extras:
            for n in (2, 3):
                item, _ = stress.skip_combinations(data, k, p, n)
                orders.append(item)
        print(
            "可达故障",
            k,
            sum(x["n"] for x in a),
            round(monotonic() - start, 2),
            flush=True,
        )
    return dict(
        summary=pd.DataFrame(counts),
        proof=pd.DataFrame(checked),
        episodes=pd.DataFrame(rows),
        envelope=pd.DataFrame(orders),
    )

"""独立从封存行情复核所有拟买股票以及持仓期间的同群，额外计算只截至 T 的同群。"""

from __future__ import annotations
from collections import defaultdict
import numpy as np
from engine.a21337_peer import graph, local_groups, peer_features
from research.regime_v4_20261219 import rawcheck
from research.regime_v4_20261219.panel import restore, model, cfg
from .config import HERE, filehash, write
from .guarded import History

PIN = "3046f3af933899eb5b35710b2b59f011312e23b248644e95a589eb6c3fe4af96"
CHECK = (0, 1, 5, 6, 12, 25, 28, 29, 33)


def cluster(series):
    assert len(series) == 40
    ix, rho = graph(series)
    x, c = local_groups(ix[None], rho[None])
    return x, c


def measures(raw, geometry, valid):
    y = raw.copy()
    members, cards = geometry
    y[:, 24:28] = cards[0]
    y[:, 26:] = np.nan
    peer_features(y[None], members, valid[None])
    return y


def one_map(data, j):
    return {int(value) for value in data[0][0, j] if value >= 0}


def scan(a, p, plans, period, loader):
    q = loader()
    days = q["days"].astype(int)
    cols = p.codes.searchsorted(q["codes"])
    np.testing.assert_array_equal(p.codes[cols], q["codes"])
    idx = {name: j for j, name in enumerate(q["codes"])}
    adj, r = rawcheck.returns(q)
    seen = 0
    previous_index = -1
    previous = None
    checks, candidates, appointments = [], [], []
    market = a.x.frame.above20.to_numpy() >= 0.5
    opened = np.where(
        market,
        (a.x.frame.score >= 70) & (a.x.frame["count"] >= 80),
        (a.x.frame.advance > 0.5) & (a.x.frame.market_vol > 1.1),
    )
    for i in sorted(plans):
        d = int(a.days[i])
        if (d < 20220101) != (period == "past"):
            continue
        t = days.searchsorted(d)
        assert days[t] == d and t >= 41 and days[t - 1] < d
        info = rawcheck.signals(t, q, adj)
        # 缓存只从上一日收盘向下一日传递。生成当天新分组只输入当日及过去 39 日。
        original = previous if previous_index == t - 1 else cluster(r[t - 40 : t])
        valid = p.valid[i, cols]
        f = measures(info, original, valid)
        if opened[i]:
            current = cluster(r[t - 39 : t + 1])
            update = measures(info, current, valid)
            previous_index = t
            previous = current
            branch = cfg.LEADER if market[i] else cfg.BREAKOUT
            j, _, _, d1 = model._rank_parts(f, p.eligible[i, cols], branch)
            j2, _, _, d2 = model._rank_parts(p.f[i], p.eligible[i], branch)
            xset = set(
                q["codes"][d1["technical"] & ((f[:, 12] >= 5) if market[i] else True)]
            )
            yset = set(
                p.codes[d2["technical"] & ((p.f[i, :, 12] >= 5) if market[i] else True)]
            )
            appointments.append(
                dict(
                    day=d,
                    raw=len(xset),
                    saved=len(yset),
                    different=len(xset ^ yset),
                    raw_first=q["codes"][j] if j >= 0 else "",
                    saved_first=p.codes[j2] if j2 >= 0 else "",
                )
            )
        for tag, age in plans[i]:
            j = idx[tag]
            old = p.f[i, cols[j]]
            y = f[j]
            flags = np.isclose(
                y[list(CHECK)], old[list(CHECK)], equal_nan=True, atol=1e-6, rtol=1e-6
            )
            checks.append(
                dict(
                    signal=int(a.days[i - age]),
                    day=d,
                    code=tag,
                    age=age,
                    graph_end=days[t - 1],
                    valid=bool(valid[j]),
                    differences=int((~flags).sum()),
                    r=y[0],
                    r3=y[1],
                    rho=y[25],
                    peer=y[28],
                    peer3=y[29],
                    breadth=y[33],
                    prior_r=old[0],
                    prior_peer=old[28],
                    prior_rho=old[25],
                    original_ok=bool(
                        old[0] > float(old[28]) + 5 and np.isfinite(old[33])
                    ),
                    fresh_ok=bool(y[0] > float(y[28]) + 5 and np.isfinite(y[33])),
                )
            )
            if age == 0:
                oldset = one_map(original, j)
                newset = one_map(current, j)
                assert j not in oldset | newset
                g = update[j]
                sl = slice(t - 13, t + 1)
                ref, high, low, op = [
                    np.rint(100 * q[name][sl, j])
                    for name in ("pre_close", "high", "low", "open")
                ]
                if ((ref > 0) & (high >= low) & (low > 0) & (op > 0)).all():
                    atr = np.mean(
                        100 * (np.maximum(high, ref) - np.minimum(low, ref)) / ref
                    )
                else:
                    atr = np.nan
                candidates.append(
                    dict(
                        day=d,
                        code=tag,
                        leader=market[i],
                        end=days[t - 1],
                        updated=days[t],
                        atr14=atr,
                        old_size=len(oldset),
                        new_size=len(newset),
                        retained=len(newset & oldset),
                        overlap=len(newset & oldset) / max(1, len(newset | oldset)),
                        original=y[25],
                        rho=g[25],
                        change=g[25] - y[25],
                        peer=g[28],
                        peer3=g[29],
                        wide=g[33],
                    )
                )
        seen += 1
        if seen % 300 == 0:
            print(period, seen, d, flush=True)
    return checks, candidates, appointments


def run():
    assert filehash(HERE / "REFRESH_PLAN.md") == PIN
    a = History()
    p = restore(False)
    plans = defaultdict(list)
    m = a.x.frame
    opened = np.where(
        m.above20 >= 0.5,
        (m.score >= 70) & (m["count"] >= 80),
        (m.advance > 0.5) & (m.market_vol > 1.1),
    )
    for t in np.flatnonzero(opened):
        # 无首名的门通过日也核验候选组，避免遗漏 D20 的分组日。
        plans[t] = []
    for t in np.flatnonzero(a.p[:, 0]):
        tag = a.x.stocks[abs(int(a.p[t, 0]))]
        for age in range(int(a.p[t, 2]) + 1):
            if t + age < len(a.days):
                plans[t + age].append((tag, age))
    results = [
        scan(a, p, plans, "past", rawcheck.past),
        scan(a, p, plans, "recent", rawcheck.recent),
    ]
    c = write("peer_rebuild", results[0][0] + results[1][0])
    signals = write("peer_refresh", results[0][1] + results[1][1])
    e = write("peer_membership", results[0][2] + results[1][2])
    assert (c.graph_end < c.day).all() and (signals.day == signals.updated).all()
    assert len(signals) == (a.p[:, 0] != 0).sum()
    print(
        "dates, rows, candidates, mismatch, gates",
        len(plans),
        len(c),
        len(signals),
        int(c.differences.sum()),
        int(e.different.sum()),
    )
    print(
        "lead change",
        int((c.original_ok != c.fresh_ok).sum()),
        "rank change",
        int((e.raw_first != e.saved_first).sum()),
    )


if __name__ == "__main__":
    run()

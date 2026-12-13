"""附加排序和过滤对原 5.5% 联动的增量，不重新选参。日期同步重抽与既有邻域。"""

from __future__ import annotations
from itertools import product
from math import prod

import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import END, POOLS, panel, window
from . import (
    allocation,
    condition_report as extra,
    conditioned,
    frontier,
    group,
    policy,
    portfolio,
    resilience,
    selection_risk,
    study,
    uncertainty,
)

HERE = extra.HERE


def prior(source, slots, sell=19):
    if slots == 1:
        return frontier.FOLDER / frontier.tag(
            "peer" if sell == 0 else source, 5.5, sell
        )
    role = "entry" if sell == 0 else "linked"
    lib = "peer" if sell == 0 else source
    return allocation.FOLDER / f"{role}-{lib}-3-100-flat-0-0"


def differences(p):
    """只用已留档的账户计算相对于不同对照的增量。"""
    days = p.days[slice(*window(p))]
    rows = []
    changes = pd.read_csv(HERE / "changes.csv")
    for src, slots, (pool, gate) in product(POOLS, (1, 3), extra.SUBJECTS):
        own = extra.tag(src, pool, gate, 19, slots)
        book = HERE / own
        net = selection_risk.series(book, days)
        for tag, base in [
            ("no_extra", prior(src, slots)),
            ("same_entry", HERE / extra.tag(src, pool, gate, 0, slots)),
            ("no_role", prior(src, slots, 0)),
        ]:
            ref = selection_risk.series(base, days)
            diff = net - ref
            for n in (10, 20, 60):
                obs = dict(
                    case=own,
                    pool=pool,
                    gate=gate,
                    source=src,
                    slots=slots,
                    control=tag,
                    total=np.expm1(net.sum()),
                    ratio=np.expm1(diff.sum()),
                    **uncertainty.resampled(diff, n),
                )
                if tag == "no_extra" and slots == 1:
                    z = changes[changes.case == own]
                    add = z.loc[z.side == "added", "net_pct"] / 100
                    old = z.loc[z.side == "removed", "net_pct"] / 100
                    obs.update(added=prod(1 + add) - 1, removed=prod(1 + old) - 1)
                    if (
                        abs(
                            (1 + obs["added"]) / (1 + obs["removed"]) - 1 - obs["ratio"]
                        )
                        > 1e-10
                    ):
                        raise ValueError("相同成交扣除后无法还原两账户之比")
                    for k in (1, 2, 3):
                        obs[f"no_top_{k}"] = (
                            np.exp(net.sum()) / prod(1 + add.nlargest(k).clip(lower=0))
                            - 1
                        )
                rows.append(obs)
    return pd.DataFrame(rows)


def candidate_risk(days):
    """分别用各候选的实际差距当门槛，与同一批去均值重抽的搜索最大值比较。"""
    _, w, base, _, _, n = conditioned.prior(days)
    summary = pd.read_csv(extra.ROOT / "selection.csv")
    states = {}
    with np.load(extra.ROOT / "draws.npz", allow_pickle=False) as archive:
        for s in summary.itertuples():
            if s.trials != n or s.block not in selection_risk.LENGTHS:
                raise ValueError("全范围与候选抽样长度不一致")
            state = states.setdefault(s.family, {})
            state[s.base] = archive[s.family + "_" + s.base]
            state[s.base + "_count"] = s.rows
            state[s.base + "_peak"] = s.peak_log
            state[s.base + "_winner"] = s.winner
    rows = []
    for src, (pool, gate) in product(POOLS, extra.SUBJECTS):
        name = extra.tag(src, pool, gate, 19, 1)
        net = selection_risk.series(HERE / name, days)
        buy = selection_risk.series(HERE / extra.tag(src, pool, gate, 0, 1), days)
        for family in states.values():
            for key, ref in (("P01", base), ("same_buy", buy)):
                if np.any(family[key] < w @ (net - ref) - 1e-8):
                    raise ValueError("候选与全范围抽样顺序或比较对象不一致")
        obs = selection_risk.summarize(states, w, base, net, buy, n)
        rows.append(obs.assign(case=name, source=src, pool=pool, gate=gate))
    return pd.concat(rows, ignore_index=True)


def ordered(x, pool, gate, low, high):
    """沿用主例邻域。保留候选的信号日顺序，开盘不可成交时不替换。"""
    days = [[] for _ in x.p.days]
    mask = (x.pct > low) & (x.pct <= high)
    f = x.obs.flags[:, 0]
    if gate:
        mask &= (f & policy.WEAK) == 0
    for i in np.flatnonzero(mask):
        t, j = x.ids[i]
        days[t].append((i, j))
    if pool:
        for ls in days:
            ls.sort(key=lambda v: not f[v[0]] & policy.CONFIRMED)
    return resilience.matrix(x.p, days)


def local(x, limits, ages):
    scope = window(x.p)
    none = np.zeros(len(x.p.days), bool)
    for pool, gate in ((0, 0), *extra.SUBJECTS):
        for low, high in limits:
            m = ordered(x, pool, gate, low, high)
            gaps = [200, 250, 300, 350, 400] if ages == (1, 120) else [300]
            for gap, slots in product(gaps, (1, 3)):
                total, dd, closed, _, win, missed, late = resilience.simulate(
                    m,
                    x.ids,
                    x.items[0],
                    x.cue[:, 0, 19],
                    slots,
                    gap,
                    *scope,
                    none,
                    none,
                )
                yield dict(
                    source=x.source,
                    low=low,
                    high=high,
                    gap=gap,
                    pool=pool,
                    gate=gate,
                    slots=slots,
                    age=f"{ages[0]}-{ages[1]}",
                    total=100 * total,
                    win=100 * win if closed else None,
                    closed=int(closed),
                    dd=100 * dd,
                    missed=int(missed),
                    delayed=int(late),
                )


def main():
    study.check_lock()
    p = panel(END)
    intervals = differences(p)
    risks = candidate_risk(p.days[slice(*window(p))])
    assets = portfolio.make_inputs(p, END)
    rows = []
    for src in POOLS:
        r = group.registry(p, src)
        for ages in group.WINDOWS:
            x = portfolio.setup(p, assets, r, "standard", *ages)
            limits = (
                list(
                    product(
                        [i / 10 for i in range(50, 61)], [9.0, 9.25, 9.5, 9.75, 10.0]
                    )
                )
                if ages == (1, 120)
                else [(5.5, 9.5)]
            )
            rows.extend(local(x, limits, ages))
    raw = pd.DataFrame(rows)
    checks = pd.read_csv(HERE / "minutes.csv")
    keys = ["source", "pool", "gate", "slots"]
    baseline = checks.query('minute=="open" and sell==19').set_index(keys)
    obs = raw.query('age=="1-120" and low==5.5 and high==9.5 and gap==300').set_index(
        keys
    )
    fields = ["total", "dd", "closed", "win"]
    if len(obs) != 16 or not np.allclose(
        obs[fields], baseline.loc[obs.index, fields], rtol=0, atol=1e-7
    ):
        raise ValueError("邻域中心无法还原")
    prior_grid = pd.read_parquet(frontier.FOLDER / "local.parquet")
    coords = ["source", "low", "high", "gap"]
    control = raw.query('age=="1-120" and pool==0 and gate==0 and slots==1').set_index(
        coords
    )
    orig = prior_grid[prior_grid.sell == 19].set_index(coords).loc[control.index]
    if len(control) != 550 or not np.allclose(
        control.total, 100 * orig.full_total, rtol=0, atol=1e-7
    ):
        raise ValueError("主例邻域口径不符")
    raw.to_csv(HERE / "nearby.csv", index=False, encoding="utf-8-sig")
    intervals.to_csv(HERE / "increment.csv", index=False, encoding="utf-8-sig")
    risks.to_csv(HERE / "search.csv", index=False, encoding="utf-8-sig")
    print("邻域复核", len(raw), "增量", len(intervals), "重抽", len(risks))


if __name__ == "__main__":
    main()

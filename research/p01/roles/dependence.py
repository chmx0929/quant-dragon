"""附加门的局部压力。分开改变买入端或卖出端，不参与选参和最大值分布。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import END, POOLS, panel, window
from . import (
    condition_report as extra,
    group,
    policy,
    portfolio,
    resilience,
    stress,
    study,
)


def perturbations(x, assets):
    """同日确定“不买弱股”和持有时“卖出走弱”分别扰动，保留未变动端。"""
    watch = stress.observation(x)
    base = stress.weakness(watch)
    if not np.array_equal(base, (x.obs.flags[:, : base.shape[1]] & policy.WEAK) != 0):
        raise ValueError("基准弱势状态错误")
    original = stress.tune_exit(x, assets, base)
    good = x.items[0][x.ids[:, 0] + 1, x.ids[:, 1], 4] < 300
    if not np.array_equal(original[0][good], x.cue[good, 0, 19]):
        raise ValueError("基准卖出日错误")
    yield "observed", "original", base, original
    for target in [*stress.KINDS, "both", "never"]:
        flags = stress.weakness(watch, target)
        replacement = stress.tune_exit(x, assets, flags)
        yield "buy_only", target, flags, original
        yield "sell_only", target, base, replacement
        yield "both", target, flags, replacement
    for tag, v in [
        ("minimum", [1, 3, 4, 5]),
        ("down", [0.5, 0.55, 0.65, 0.7, 0.75]),
        ("fall", [0.005, 0.0075, 0.0125, 0.015, 0.02]),
    ]:
        for value in v:
            flags = stress.weakness(watch, **{tag: value})
            yield tag, str(value), flags, stress.tune_exit(x, assets, flags)
    for hold, drop in product((2, 3, 4, 5, 6), (3, 4, 5, 6, 7)):
        yield (
            "expiry",
            f"{hold}/{drop}",
            base,
            stress.tune_exit(x, assets, base, trail=drop / 100.0, hold=hold),
        )
    for method in [1, 2, 3]:
        yield (
            "exception",
            str(method),
            base,
            stress.tune_exit(x, assets, base, method=method),
        )


def run(x, assets, expected):
    rows, planned = [], []
    dates = window(x.p)
    no = np.zeros(len(x.p.days), bool)
    original = x.obs.flags[:, 0]
    for axis, value, weak, timing in perturbations(x, assets):
        flags = original.copy()
        flags[weak[:, 0]] |= policy.WEAK
        flags[~weak[:, 0]] &= np.iinfo(flags.dtype).max ^ policy.WEAK
        for pool in [0, 12]:
            ordered = extra.ordering(x, pool, 4, flags)
            m = resilience.matrix(x.p, ordered)
            if axis == "observed":
                for sell in (0, 19):
                    check = extra.tag(x.source, pool, 4, sell, 1)
                    fixed = stress.fixed_budget(x, m[:, 0], (x.cue[:, 0, sell],))
                    ref = expected.loc[check]
                    if (
                        fixed["full_closed"] != ref.closed
                        or fixed["full_wins"] != ref.wins
                    ):
                        raise ValueError("按限价预留不得改变单仓交易时点或盈亏方向")
                    planned.append(
                        dict(case=check, source=x.source, pool=pool, sell=sell, **fixed)
                    )
            for slots in [1, 3]:
                name = extra.tag(x.source, pool, 4, 19, slots)
                r = resilience.simulate(
                    m, x.ids, x.items[0], timing[0], slots, 300, *dates, no, no
                )
                obs = dict(
                    total=100 * r[0],
                    dd=100 * r[1],
                    closed=int(r[2]),
                    wins=int(r[3]),
                    win=100 * r[4],
                    missed=int(r[5]),
                    delayed=int(r[6]),
                )
                if axis == "observed" or (axis == "expiry" and value == "4/5"):
                    if not np.allclose(
                        list(obs.values()),
                        expected.loc[name, list(obs)].astype(float),
                        atol=1e-8,
                        rtol=0,
                    ):
                        raise ValueError("未复现原单仓或三仓")
                rows.append(
                    dict(
                        case=name,
                        source=x.source,
                        pool=pool,
                        slots=slots,
                        axis=axis,
                        value=value,
                        **obs,
                    )
                )
    return rows, planned


def main():
    study.check_lock()
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    expected = (
        pd.read_csv(extra.HERE / "accounts.csv")
        .query('slice=="full"')
        .set_index("case")
    )
    rows, cash = [], []
    for source in POOLS:
        x = portfolio.setup(p, assets, group.registry(p, source), "standard")
        a, b = run(x, assets, expected)
        rows.extend(a)
        cash.extend(b)
    for path, items in [("dependence", rows), ("limit", cash)]:
        pd.DataFrame(items).to_csv(
            extra.HERE / (path + ".csv"), index=False, encoding="utf-8-sig"
        )
        print(path, len(items))


if __name__ == "__main__":
    main()

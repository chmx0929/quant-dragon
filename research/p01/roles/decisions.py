"""对照 0/4/19 和 12/4/19 单仓，在信号当晚记录序位、同群状态及实际拟单。

仅核对已封存的 2022–2026 历史。先按收盘信息固定结果，再附加次日是否能买。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import END, POOLS, panel
from . import attribution, group, opportunity, portfolio, stress, study
from .condition_report import HERE, tag


def status(q, pool, folder):
    picks = attribution.arrange(q, pool, 4)
    best = q.idx.isin(picks.idx)
    nav = pd.read_csv(folder / "nav.csv", dtype={"day": str}).set_index("day")
    orders = pd.read_csv(folder / "orders.csv", dtype={"signal": str})
    free = q.signal.map(nav.positions).eq(0)
    active = best & free
    if (
        not np.array_equal(q.loc[active, "idx"], orders.candidate)
        or not np.array_equal(q.loc[active, "signal"], orders.signal)
        or not np.array_equal(q.loc[active, "code"], orders.code)
        or not np.array_equal(q.loc[active, "bought"], orders.entry.notna())
        or int(nav.bids.sum()) != int(active.sum())
    ):
        raise ValueError("收盘名次或可用名额没有还原实际单仓订单")
    return best, np.select(
        [q.weak, ~best, ~free], ["避弱剔除", "排序靠后", "收盘有仓"], default="拟买"
    )


def one_source(x):
    q = opportunity.candidates(x, "limit")
    sig = pd.read_csv(HERE / "signals.csv", dtype={"day": str, "confirmed": str})
    sig = sig[sig.source.eq(x.source)].rename(
        columns={"candidate": "idx", "day": "signal"}
    )
    q = q.merge(
        sig,
        on=["idx", "code", "signal", "wave", "weak"],
        how="left",
        sort=False,
        validate="one_to_one",
    )
    if (
        q.source.isna().any()
        or len(q) != len(sig)
        or (q.confirmed.fillna("") >= q.signal).any()
    ):
        raise ValueError("信号日期、群组或观测有误")
    peers = stress.observation(x)[q.idx, 0]
    flags = []
    for i, field in ((2, "flex"), (3, "followers")):
        n, down, avg = peers[:, i].T
        if not np.array_equal(n, q[field + "_n"]):
            raise ValueError("同行数量不一致")
        q[field + "_down"] = down.astype(int)
        q[field + "_avg"] = np.where(n > 0, avg * 100, np.nan)
        flags.append((n >= 2) & (down >= 0.6 * n - 1e-10) & (avg <= -0.01 + 1e-10))
        q[field + "_weak"] = flags[-1]
    if not np.array_equal(q.weak, flags[0] | flags[1]):
        raise ValueError("独立还原的筛除条件不同")
    for pool in [0, 12]:
        key = tag(x.source, pool, 4, 19, 1)
        q["first_" + str(pool)], q["action_" + str(pool)] = status(q, pool, HERE / key)
    return q


def main():
    study.check_lock()
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    q = pd.concat(
        [
            one_source(portfolio.setup(p, assets, group.registry(p, src), "standard"))
            for src in POOLS
        ],
        ignore_index=True,
    )
    q.rename(columns={"bought": "eligible_open", "entry": "next_day"}).to_csv(
        HERE / "decisions.csv", index=False, encoding="utf-8-sig"
    )
    print(q.groupby(["source", "action_0", "bought"]).size())


if __name__ == "__main__":
    main()

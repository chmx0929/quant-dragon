"""限涨后附加角色方案的行情口径、复权和成交压力。原始 P01 候选与退出底表固定。"""

from __future__ import annotations

from copy import copy
import gc
from itertools import product
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from research.concept_roles.rotation import pools, robust
from research.concept_roles.rotation.common import END, POOLS, panel, save, window
from research.subjective.corelab import pricing
from research.subjective.corelab.common import reprice
from . import allocation, condition_report as review, group, portfolio, study


def run(p, assets, source, test, opts=None, books=None):
    if opts is None:
        reg = group.registry(p, source)
    else:
        waves, roles, _ = pools.detect(p, source, **opts)
        with patch.object(pools, "load", return_value=(waves, roles)):
            reg = group.registry(p, source)
    x = portfolio.setup(p, assets, reg, "standard")
    results = []
    for a, b in ((0, 0), *review.SUBJECTS):
        offers = review.ordering(x, a, b, x.obs.flags[:, 0])
        for size, sell in product((1, 3), (0, 19)):
            account = allocation.run(
                x, "linked" if sell else "entry", offers, size, 1.0, *window(p)
            )
            tag = review.tag(source, a, b, sell, size)
            if books is not None:
                books[tag] = account
            results.append(
                dict(
                    source=source,
                    scenario=test,
                    pool=a,
                    gate=b,
                    sell=sell,
                    slots=size,
                    **account.metrics(tag),
                )
            )
    return results


def main():
    study.check_lock()
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    results = []
    books = {}
    for source in POOLS:
        results.extend(run(p, assets, source, "original", books=books))
    evidence = robust.executions(books)
    blockers, files = robust.confirm_auctions(p, evidence)
    save(review.HERE / "auction_sources.json", files)
    evidence.to_csv(review.HERE / "auctions.csv", index=False, encoding="utf-8-sig")
    del books
    for test, mask in blockers.items():
        alt = copy(p)
        alt.buy = p.buy & ~mask
        alt.sell = p.sell & ~mask
        prices = portfolio.make_inputs(alt, END)
        for source in POOLS:
            results.extend(run(alt, prices, source, test))
        del alt, prices
    for source in POOLS:
        for test, args in robust.VARIANTS.items():
            results.extend(run(p, assets, source, test, args))
            gc.collect()
            print(source, test, len(results), flush=True)
    p.factor = pricing.factor_from_ref(p)[0]
    reprice(p)
    assets = portfolio.make_inputs(p, END)
    for source in POOLS:
        results.extend(run(p, assets, source, "ref", {}))
    observed = pd.DataFrame(results)
    known = pd.read_csv(review.HERE / "minutes.csv")
    raw = known[known.minute == "open"].set_index("case")
    actual = observed[observed.scenario == "original"].set_index("case").loc[raw.index]
    fields = ["closed", "total", "win", "dd"]
    if not np.allclose(actual[fields], raw[fields], atol=1e-7, rtol=0):
        raise ValueError("未还原原账户")
    other = pd.read_csv(robust.FOLDER.parent / "interaction/resilience/scenarios.csv")
    fixed = observed[(observed.pool == 0) & (observed.gate == 0)].copy()
    fixed["method"] = np.where(fixed.sell == 19, "linked", "entry")
    keys = ["scenario", "source", "slots", "method"]
    comp = other[other.method.isin(["linked", "entry"])].set_index(keys)
    if len(comp) != len(fixed) or not np.allclose(
        fixed.set_index(keys).loc[comp.index, fields], comp[fields], atol=1e-7, rtol=0
    ):
        raise ValueError("基本情景和前次计算不同")
    observed.to_csv(review.HERE / "scenarios.csv", index=False, encoding="utf-8-sig")
    print("交叉情景核对完成", len(observed))


if __name__ == "__main__":
    with threadpool_limits(limits=1, user_api="blas"):
        main()

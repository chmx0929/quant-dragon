"""把高板候选放回先前的报价、卖出、预算搜索中。保留相同月份共同翻转和重复路径。"""

from __future__ import annotations

from itertools import product
from unittest.mock import patch

import numpy as np
import pandas as pd

from research.auction_v4_20261219 import single_confidence as prior
from research.auction_v4_20261219.combine import heat_flags
from research.auction_v4_20261219.confidence import maximum, sets
from research.auction_v4_20261219.config import table
from research.auction_v4_20261219.reoffer import policy
from research.auction_v4_20261219.uncertainty import logret

from .accounts import MAIN, SOFT, H, L, V, X, Y, variant
from .prices import high, top_by
from .smooth import AVG, HALF, THRESHOLDS, WINDOWS
from .tests_market import AGES


def capture(a):
    """只在当前离线进程拦截旧统计入口的实参，调用完成即恢复。原程序和保存文件保持原样。"""
    store = []

    def take(*params):
        store.append(params)
        return []

    with patch.object(prior, "maximum", take):
        prior.combined(
            a,
            MAIN,
            "matched",
            prior.partial.samples(False),
            sets(a),
            prior.proxy.plans(a)[0],
            False,
        )
    assert prior.maximum is maximum and len(store) == 1
    names, paths, first, targets, s, mode, draws = store[0]
    assert len(paths) == 13554 and s == MAIN and mode == "matched"
    # 用原始参数重做 3 组窗口，逐一核对全部原始结果。
    x = pd.DataFrame(maximum(names, paths, first, targets, s, mode, draws)).set_index(
        ["tag", "block"]
    )
    ref = table("single_multiple")
    old = ref[(ref.start == s) & (ref["mode"] == mode)].set_index(["tag", "block"])
    for key in ("maximum", "single", "relative", "stat"):
        np.testing.assert_allclose(x[key], old.loc[x.index, key], rtol=1e-9, atol=1e-10)
    return paths


def matrix(a, q, z, e):
    u = np.unique(a.days[a.days >= MAIN] // 100, return_inverse=True)[1].ravel()

    def month(item, r=None):
        b, rule, _ = item[1]
        return np.bincount(u, logret(b.run(MAIN, r or rule)))

    ref = month(q[V])
    keys = []
    stuff = []

    def insert(label, item, r=None):
        keys.append(label)
        stuff.append(month(item, r) - ref)

    for tag, q0 in q.items():
        if tag != V:
            insert(tag, q0)
    for source, series in [("full", z.board), ("old", z.older_top)]:
        for span, level in product(WINDOWS, THRESHOLDS):
            flag = high(series, span, level).to_numpy()
            for key in [H, L]:
                b = q[key][0]
                insert(
                    f"{source}_{span}_{level}_{key}_skip", variant(b, q[key], skip=flag)
                )
                insert(
                    f"{source}_{span}_{level}_{key}_half",
                    variant(b, q[key], factor=np.where(flag, 0.5, 1.0)),
                )
    for lev in (90, 95, 100):
        cold, hot = heat_flags(a, lev)
        for bp, prem in product((0, 25, 40, 45, 50, 55, 60, 75), (15, 25, 35)):
            name = f"quote_{lev}_{bp}_{prem}"
            insert(
                name, variant(a, q[H], discount=cold * bp, skip=hot), policy(prem, 2)
            )
    for age in AGES:
        raw = top_by(e, z.index, mask=e.age.ge(age))
        insert(f"age_{age}", variant(q[L][0], q[L], skip=high(raw).to_numpy()))
    assert len(set(keys)) == len(keys)
    result = np.stack(stuff)
    result[abs(result) < 1e-11] = 0.0
    return keys, result


def adjust(a, q, z, e):
    old = capture(a)
    keys, current = matrix(a, q, z, e)
    names = [H, L, X, Y, SOFT, HALF, AVG, "half_R25", "half_steady", "avg_steady"]
    target = current[[keys.index(k) for k in names]]
    data = np.vstack([old, current])
    out = pd.DataFrame(maximum(names, data, len(old), target, MAIN, "matched", 8192))
    out = out.rename(columns={"sizes": "this_round", "sizing": "this_rules"})
    out["previous"] = len(old)
    out["unique_rounded"] = len(np.unique(np.round(data, 9), axis=0))
    return out

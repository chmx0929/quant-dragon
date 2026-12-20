"""固定换股条件，只改变旧股未卖时允许并存的快侧资金。扰动后沿新路径逐次确定干预日。"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace

import numpy as np
import pandas as pd

from . import (
    auctionproof,
    boundary,
    credible,
    finalists,
    footprint,
    inputs,
    ledger,
    oracle,
    storage,
)
from . import engine as e

KEYS = ("L35", "L35_part", "L35_U", "L45", "L45_U")
CAPS = (625, 75, 100)


def budget(policy, cap):
    assert all(x.left.cap == 100 and x.left.feasible for x in policy.values())
    return {
        d: replace(plan, left=plan.left._replace(cap=cap)) for d, plan in policy.items()
    }


def failed(data, p, kind):
    """每次只用上一个收盘的计划指定下一次故障。无需知道新单是否实际会成交。"""
    ev = e.faults(data.t)
    lo = data.lo()
    pos = 0
    x = e.run(data, p, shock=ev)
    at = []
    while True:
        # 第一笔尚未检查的同晚申报在本轮干预之后仍可能出现。
        dates = np.flatnonzero(x[2][pos:, 0, 4] == 2)
        assert not np.any(x[2][:, 1, 4] == 2)
        if not len(dates):
            break
        j = int(dates[0]) + pos
        s = int(x[2][j, 0, 5]) - 1
        i = lo + j + 1
        assert i < len(data.days) and 0 <= s < i - 1
        code = data.t.code[s]
        assert code >= 0 and code != data.t.code[i - 1]
        at.append(data.days[i])
        if kind == "half":
            # 当日每份卖单第一次可成交仅成交一半，未成余份延续。
            ev[i, 5] = 50
        elif kind == "new_failed":
            ev[i, 3] = 1
        else:
            for k in range(i, min(i + int(kind), len(data.days))):
                assert ev[k, 1] in (0, code + 1)
                ev[k, 1] = code + 1
        prev = x
        x = e.run(data, p, shock=ev)
        pos = j + 1
        np.testing.assert_array_equal(prev[1].to_numpy()[:pos], x[1].to_numpy()[:pos])
        np.testing.assert_array_equal(prev[2][:pos], x[2][:pos])
        np.testing.assert_array_equal(prev[3][:pos], x[3][:pos])
        if kind == "new_failed":
            assert x[1].swap_buys.iloc[pos] == 0
        elif kind != "half":
            for k in range(pos, min(pos + int(kind), len(x[1]))):
                w = x[3][k]
                due = w[w[:, 0] == s + 1]
                assert len(due) and not np.any(due[:, 2] > 0)
    assert len(at) == int(x[1].swap_orders.sum())
    return ev, " ".join(map(str, at))


def run(data, raw):
    src = credible.strict(data)
    blank = auctionproof.quotes(data)[1]["none"]
    first, extra = boundary.make(data)
    q = {**first, **extra}
    base = storage.get("footprint", "summary").set_index(["tag", "source"])
    cases = defaultdict(list)
    for key in (*finalists.KEYS[:6], *KEYS):
        for cap in CAPS if key in KEYS else (0,):
            plan = budget(q[key], cap) if cap else q[key]
            label = 62.5 if cap == 625 else cap
            info = dict(tag=key, cap=label)
            if cap in (0, 100):
                a = base.loc[key, "strict"]
                risk = storage.get("footprint", "risk").query(
                    "tag==@key and source=='strict'"
                )
                swaps = storage.get("footprint", "swaps").query(
                    "tag==@key and source=='strict'"
                )
            else:
                result = footprint.inspect(src, plan, raw, "matched", inputs.FIRST)
                a = result["summary"].iloc[0]
                risk = result["risk"]
                swaps = result["swaps"]
                cases["checks"].append(result["checks"].assign(**info, case="minute"))
            cases["path"].append(pd.DataFrame([{**a.to_dict(), **info}]))
            cases["risk"].append(risk.assign(**info, source="strict"))
            if len(swaps):
                cases["swaps"].append(swaps.assign(**info, source="strict"))
            for name, sample, mode, start in (
                ("main", data, "matched", inputs.FIRST),
                ("strict", src, "matched", inputs.FIRST),
                ("recent", src, "matched", inputs.DIRECT),
                ("hard", src, "hard", inputs.FIRST),
                ("late", src, "joint_late", inputs.FIRST),
                *(
                    (k, src, "matched", inputs.FIRST)
                    for k in ("new_failed", "half", "1", "2")
                    if cap
                ),
            ):
                calendar = ""
                if name in ("new_failed", "half", "1", "2"):
                    shock, calendar = failed(sample, plan, name)
                else:
                    shock = None
                stat, day, banks, lots = e.run(sample, plan, start, mode, shock)
                g = ledger.record(day)
                deal = ledger.trades(sample, g, lots)
                ledger.validate(sample, stat, g, banks, lots, deal)
                if name == "hard":
                    # 换一条现有实现验算。撤掉全部开盘信息，再用原始分钟计数判断五次穿价。
                    plain = e.run(blank, plan, mode="fiveKnown")
                    np.testing.assert_allclose(plain[0], stat, atol=1e-10)
                    np.testing.assert_allclose(plain[1], day, atol=1e-10)
                    np.testing.assert_allclose(plain[2], banks, atol=1e-10)
                    np.testing.assert_allclose(plain[3], lots, atol=1e-10)
                    assert (
                        oracle.verify(blank, plan, raw, mode="fiveKnown")["delta"]
                        < 1e-9
                    )
                else:
                    verify = oracle.verify(
                        sample, plan, raw, start=start, mode=mode, shock=shock
                    )
                    cases["checks"].append(
                        pd.DataFrame([dict(**info, case=name, **verify)])
                    )
                if name == "strict":
                    np.testing.assert_allclose(
                        stat[["win", "gain", "dd", "sharpe"]].to_numpy(),
                        a[["win", "gain", "dd", "sharpe"]].to_numpy(float),
                        atol=1e-8,
                    )
                    cases["annual"].append(
                        pd.DataFrame(ledger.annual(key, g, cap=label))
                    )
                m = banks[:, 0]
                sync = m[:, 4] == 2
                if sync.any():
                    before = (m[sync, 1] + m[sync, 2]) / (m[sync, 0] + m[sync, 1])
                    assert np.all(before <= label * 0.01 + 1e-10)
                    largest = before.max()
                else:
                    largest = 0.0
                cases["outcomes"].append(
                    pd.DataFrame(
                        [
                            {
                                **info,
                                **stat.to_dict(),
                                "case": name,
                                "dates": calendar,
                                "tied": (g.gross + g.reserved).max(),
                                "left_max": largest,
                                "peak": g.gross.max(),
                                "double": int((g.held >= 2).sum()),
                            }
                        ]
                    )
                )
        print("账户占用", key, flush=True)
    return {k: pd.concat(v, ignore_index=True) for k, v in cases.items()}

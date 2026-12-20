"""独立的单股委托压力试验。可将预算拆成两档预先提交的买单，卖出时合并同一只股票。

所有报价先由参考价和信号确定。成交时才检查开盘与整日价位。
买入后不补第二天的缺口，预算未用部分留在现金。分档只作敏感性对照。
"""

from __future__ import annotations
from math import prod
import numpy as np
import pandas as pd
from online.a21337.portfolio import limit_price
from .engine import simulate, metrics, SID, CAP, HOLD, TRAIL, NORMAL, LOW, WINDOW
from .revisit import full_book
from .nested import fixed
from .validation import COLD, persist, edge, ASSUME


def quotations(p, ref, floor, ceiling, safety=0, weight=1):
    initial = -50 if p[SID] > 0 else 0
    old = limit_price(ref, floor, ceiling, initial)
    tighter = limit_price(ref, floor, ceiling, int(p[CAP]))
    bid = min(old, tighter + safety)
    if bid == old or weight == 1:
        return [(bid, 1.0)]
    return [(old, 1 - weight), (bid, weight)]


def walk(
    x,
    plan,
    start,
    mode,
    penetration=1,
    safety=0,
    weight=1,
    constant=False,
    omit=-1,
    clearance_bp=0,
):
    """未获证实的竞价和盘中成交需穿过指定深度。固定价差与参考价基点要求取较大者。"""
    c = 1.0
    pos = None
    pending = None
    history = {True: [], False: []}
    log = []
    peak = 1.0
    for t in range(x.days.searchsorted(start), len(x.days)):
        day = int(x.days[t])
        sold = win = order = bought = deferred = verify = 0
        used = 0.0
        gain = rate = value = 0.0
        if pending is not None:
            assert pos is None
            s, portion = pending
            assert s == t - 1
            entry = plan[s]
            src, j = x.bars.index[int(abs(entry[SID]))]
            assert x.bars.sessions[src] == x.days[s] and x.bars.sessions[src + 1] == day
            q = x.bars.values[src + 1, j]
            ref, floor, up = map(int, q[[0, 6, 5]])
            if q[9] and 0 < floor < ref < up < 9999900:
                offers = quotations(entry, ref, floor, up, safety, weight)
                quote_base = limit_price(ref, floor, up, -50 if entry[SID] > 0 else 0)
                evidence = bool(q[12]) and (mode == "matched" or day >= 20250116)
                units = 0.0
                for price, w in offers:
                    minimum = max(penetration, (ref * clearance_bp + 9999) // 10000)
                    clear = 1 if evidence and q[1] < price else minimum
                    if t == omit or not (
                        q[3] > 0
                        and price - q[3] >= clear
                        and floor <= q[1] <= up
                        and q[7] > 0
                    ):
                        continue
                    paid = min(price, q[1] if evidence else q[2])
                    verify = max(verify, int(not evidence and q[1] < price))
                    amount = (
                        c * portion * w * paid / (quote_base if constant else price)
                    )
                    used += amount
                    units += amount / (paid * q[7] * 0.01)
                if used:
                    cost = used / units
                    pos = dict(
                        start=s,
                        src=src,
                        j=j,
                        units=units,
                        cost=cost,
                        top=cost,
                        due=None,
                    )
                    bought = 1
                    c -= used
            pending = None
        if pos is not None:
            s = pos["start"]
            age = t - s
            src, j = pos["src"], pos["j"]
            assert x.bars.sessions[src + age] == day
            q = x.bars.values[src + age, j]
            if pos["due"] is not None:
                assert t >= pos["due"] and age >= 2 and not bought
                px = 0.0
                if q[10] and q[1] > q[6]:
                    verified = q[12] and (mode == "matched" or day >= 20250116)
                    px = (q[1] if verified else max(q[3], q[6])) * 0.01 * q[7]
                    verify = int(not verified)
                elif q[11] and q[1] == q[6] and q[2] > q[6]:
                    px = q[6] * 0.01 * q[7]
                if px > 0:
                    gain = px / pos["cost"] - 1
                    c += px * pos["units"]
                    history[plan[s, SID] > 0].append(gain)
                    sold = 1
                    win = int(gain > 1e-11)
                    pos = None
                else:
                    deferred = 1
            if pos is not None:
                assert np.isfinite(q[8]) and q[8] > 0
                pos["top"] = max(pos["top"], q[8])
                value = q[8] * pos["units"]
                draw = plan[s, TRAIL]
                if pos["due"] is None and (
                    age >= plan[s, HOLD]
                    or (draw and q[8] <= pos["top"] * (1 - 0.01 * draw + 1e-11))
                ):
                    pos["due"] = t + 1
        if pos is None and plan[t, SID]:
            r = history[plan[t, SID] > 0]
            k = int(plan[t, WINDOW])
            reduced = len(r) >= k and prod(v + 1 for v in r[-k:]) < 1 - 1e-11
            rate = plan[t, LOW] if reduced else plan[t, NORMAL]
            pending = (t, rate)
            order = 1
        nav = c + value
        peak = max(peak, nav)
        assert c >= 0 and (not order or 0 < rate <= 0.5)
        log.append(
            (
                day,
                nav,
                c,
                1 - nav / peak,
                sold,
                win,
                gain,
                int(pos is not None),
                order,
                rate,
                bought,
                used,
                deferred,
                verify,
            )
        )
    cols = "day nav cash drawdown sold win gain held order fraction bought cash_used deferred verify".split()
    return pd.DataFrame(log, columns=cols).set_index("day").assign(veto=0)


def run():
    rows = []
    for early in (False, True):
        b = full_book(early)
        x = b.x
        schedules = {k: b.plan(v) for k, v in fixed().items()}
        variants = [
            ("V4", "V4", {}),
            ("L50H", "L50H", {}),
            ("L30H", "L30H", {}),
            ("TICK1", "L50H", dict(safety=1)),
            ("TICK2", "L50H", dict(safety=2)),
            ("HALF", "L50H", dict(weight=0.5)),
            ("SAME_QTY", "L50H", dict(constant=True)),
            ("L50", "L50", {}),
            ("H12", "H12", {}),
        ]
        for lo, period in COLD.items():
            if (lo < 20170101) != early:
                continue
            for mode in ASSUME:
                for code, base, settings in variants:
                    p = schedules[base]
                    for width in (1, 2, 3, 4, 5):
                        f = walk(x, p, lo, mode, penetration=width, **settings)
                        if not settings and width == 1:
                            ref = simulate(x, p, lo, mode=mode)
                            cols = list(f.columns.drop("veto"))
                            np.testing.assert_allclose(
                                f[cols],
                                ref[cols],
                                atol=1e-10,
                                rtol=0,
                                err_msg=f"{lo} {mode} {code}",
                            )
                        v = metrics(f)
                        v.pop("veto")
                        rows.append(
                            dict(code=code, mode=mode, width=width, period=period, **v)
                        )
            print(period, flush=True)
    result = persist(
        "penetration", edge(pd.DataFrame(rows), ["period", "mode", "width"])
    )
    q = result[result["mode"].eq("matched") & result.period.eq("direct")]
    print(q.pivot(index="code", columns="width", values="diff_gain").round(4))


if __name__ == "__main__":
    run()

"""给每个快侧决策附上实际可知的条件，再逐次改变一次放行与否。干预只用于事后解释。"""

from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd

from . import credible, cycles, effects, inputs, oracle, storage, timing
from . import engine as e

# 顺序只决定解释中第一个失败的条件，信号本身不依赖这些标签。
TESTS = (
    "occupied",
    "different",
    "slot",
    "eligible",
    "budget",
    "age",
    "market",
    "quality",
    "edge",
)
NAMES = cycles.REPORT


def reasons(src, plan, res, beg):
    t = src.t
    _, g, banks, lots = res
    p = timing.prototype(plan).left
    assert (
        p.feasible == 1
        and p.arm == 0
        and p.parallel == p.share == p.unit == 100
        and p.hold == 7
    )
    assert p.filter == 0 and p.both == 1 and p.quality in (3, 7) and p.style == 4
    first = src.lo(beg)
    notes = []
    for offset in np.flatnonzero(t.code[first : first + len(g) - 1] >= 0):
        i = first + offset
        c = t.code[i]
        b = banks[offset, 0]
        now = lots[offset]
        fresh = now[:, 3] > 0
        busy = now[:2][fresh[:2]]
        assert len(busy) == b[11]
        equity = b[0] + b[1]
        factor = t.budget[0, p.arm, i]
        cash = b[0] / equity
        exposure = b[1] / equity
        cap = p.cap / 100
        q = src.feed.q[i, p.quality] * 100
        m = src.feed.m[i, p.market] * 100
        basic = min(0.625, (0.25 if b[10] < 1.0 - 1e-11 else 0.5) * factor)
        allow = min(cash, cap - exposure, basic)
        np.testing.assert_allclose(
            [basic, q, m], [b[6], b[8] * 100, b[9] * 100], atol=1e-10
        )
        if len(busy) == 1:
            v = busy[0]
            j = int(v[0]) - 1
            old = t.code[j]
            age = i - j
            last = v[5] if age == 1 else t.bars[i - 1, old, 8]
            today = t.bars[i, old, 8]
            unit = max(0.01, src.feed.atr[j] / 100.0)
            h = 50 * (
                np.clip((today / last - 1) / unit, -1, 1)
                + np.clip(1 + 2 * (today / v[6] - 1) / unit, -1, 1)
            )
            np.testing.assert_allclose([h, q, m], [v[29], v[30], v[31]], atol=1e-8)
            holding = src.names[old]
            trigger = bool((v[18:20] == 7).any())
            previous = t.day[j]
            renewal = bool(v[32])
        else:
            h = np.nan
            age = previous = 0
            holding = ""
            trigger = renewal = False
        same = any(t.code[int(j) - 1] == c for j in now[fresh, 0])
        flags = (
            len(busy) > 0,
            not same,
            len(busy) == 1,
            factor > 0,
            allow >= 0.05 - 1e-12,
            age >= p.start,
            m >= p.surround - 1e-9,
            q >= p.hurdle - 1e-9,
            q - h >= p.edge - 1e-9,
        )
        passed = next((j for j, on in enumerate(flags) if not on), len(TESTS))
        used = int(b[4]) == 2
        assert used == all(flags), (t.day[i], used, flags)
        if used:
            np.testing.assert_allclose(b[2], allow * equity, atol=1e-10)
        notes.append(
            dict(
                signal=t.day[i],
                day=t.day[i + 1],
                name=src.names[c],
                position=previous,
                old=holding,
                before=len(busy),
                age=age,
                cash=cash,
                old_value=exposure,
                cap=cap,
                base=basic,
                available=max(allow, 0),
                quality=q,
                quality_min=p.hurdle,
                market=m,
                strength=h,
                edge=q - h,
                passed=passed,
                stop=TESTS[passed] if not used else "go",
                booked=used,
                replaced=trigger,
                extended=renewal,
                eligible=passed >= 7,
                freeze=b[2] if used else 0.0,
                bought=bool(g.swap_buys.iloc[offset + 1]),
                slot=i,
            )
        )
    x = pd.DataFrame(notes)
    assert x.booked.sum() == g.swap_orders.sum()
    assert x.bought.sum() == g.swap_buys.sum()
    return x


def force_one(src, policy, origin, mode, end, base, records):
    done = []
    lo = src.lo(origin)
    for t in records[records.eligible].itertuples():
        # 仅改这一天的比较结果。两个受测持仓规则都不会把换股质量分送入预算、调拨或保护函数。
        changed = timing.force(src, policy, t.slot, not t.booked)
        alt = e.run(changed, policy, start=origin, mode=mode, end=end)
        idx = t.slot - lo
        np.testing.assert_array_equal(alt[1].to_numpy()[:idx], base[1].to_numpy()[:idx])
        np.testing.assert_array_equal(alt[2][:idx], base[2][:idx])
        np.testing.assert_array_equal(alt[3][:idx], base[3][:idx])
        np.testing.assert_array_equal(alt[2][idx, :, :2], base[2][idx, :, :2])
        np.testing.assert_array_equal(alt[3][idx, :, :18], base[3][idx, :, :18])
        np.testing.assert_array_equal(
            alt[1].nav.iloc[: idx + 1], base[1].nav.iloc[: idx + 1]
        )
        yes, no = (base, alt) if t.booked else (alt, base)
        assert yes[2][idx, 0, 4] == 2 and no[2][idx, 0, 4] != 2
        positive = effects.attr(src, yes) - effects.attr(src, no)
        delta = positive.sum()
        assert abs(delta - (np.log1p(yes[0].gain) - np.log1p(no[0].gain))) < 1e-9
        done.append(
            dict(
                signal=t.signal,
                day=t.day,
                booked=t.booked,
                filled=bool(yes[1].swap_buys.iloc[idx + 1]),
                before=t.old,
                after=t.name,
                strength=t.strength,
                quality=t.quality,
                edge=t.edge,
                market=t.market,
                active=bool(np.any(yes[3][idx, :2, 18:20] == 7)),
                target=positive[t.slot].sum(),
                prior=positive[: t.slot].sum(),
                later=positive[t.slot + 1 :].sum(),
                total=delta,
                gain_yes=yes[0].gain,
                gain_no=no[0].gain,
                dd_yes=yes[0].dd,
                dd_no=no[0].dd,
                sharpe_yes=yes[0].sharpe,
                sharpe_no=no[0].sharpe,
                advantage=delta if t.booked else -delta,
            )
        )
    return pd.DataFrame(done)


def run(data, early, raw):
    cases = defaultdict(list)
    strict = credible.strict(data)
    match = storage.get("overlap", "outcomes").set_index(["tag", "cap", "case"])
    for label, sample, beg, end, mode in (
        ("main", data, inputs.FIRST, None, "matched"),
        ("strict", strict, inputs.FIRST, None, "matched"),
        ("late", strict, inputs.FIRST, None, "joint_late"),
        ("recent", strict, inputs.DIRECT, None, "matched"),
        ("past", data, 20170101, 20230101, "matched"),
        ("early", early, 20110101, 20170101, "matched"),
    ):
        plans = cycles.scenarios(sample)
        for k in NAMES:
            p = plans[k]
            base = e.run(sample, p, beg, mode, end=end)
            info = dict(tag=k, source=label)
            if label in ("main", "strict", "recent", "late"):
                expected = match.loc[
                    k.removesuffix("_75"), 75 if k.endswith("_75") else 100, label
                ]
                np.testing.assert_allclose(
                    base[0], expected[e.FIELDS].to_numpy(float), atol=1e-9
                )
            x = reasons(sample, p, base, beg)
            local = force_one(sample, p, beg, mode, end, base, x)
            cases["seen"].append(x.drop(columns="slot").assign(**info))
            cases["turn"].append(local.assign(**info))
            summaries = []
            for case, open_days in (
                ("normal", None),
                ("always", True),
                ("never", False),
            ):
                z = (
                    sample
                    if open_days is None
                    else timing.force(sample, p, x.slot.values, open_days)
                )
                result = e.run(z, p, beg, mode, end=end)
                proof = oracle.verify(
                    z, p, {} if label == "early" else raw, start=beg, mode=mode, end=end
                )
                cases["checks"].append(pd.DataFrame([dict(**info, case=case, **proof)]))
                if case == "never":
                    assert not result[1].swap_orders.any()
                summaries.append(dict(**info, case=case, **result[0].to_dict()))
            cases["summary"].append(pd.DataFrame(summaries))
        print("逐次更改候选判断", label, flush=True)
    return {k: pd.concat(v, ignore_index=True) for k, v in cases.items()}

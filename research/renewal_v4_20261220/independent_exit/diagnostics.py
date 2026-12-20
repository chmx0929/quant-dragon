"""只读复核入选行。比较年度、交易时序和慢侧分批受新首名影响的幅度。"""

from __future__ import annotations

from math import comb

import numpy as np

from research.exit_v4_20261220 import accounts
from research.rotation_v4_20261220 import auctionproof

from .. import (
    ablate,
    account,
    bounds,
    decisions,
    execution,
    integrity,
    ledger,
    omission,
    pair,
    performance,
    sensitivity,
)
from .. import common as c
from ..inputs import DIRECT, FIRST
from . import grid


def variants(src, config):
    p = grid.schedules(src, config)
    gh = pair.read(src)
    for n in (40, 45):
        # 与主试验固定第六日相同。第七日对照则只拆掉 80% 这一份的首名开关，20% 不动。
        for first in (6, 7):
            p[f"D{first}_{n}"] = c.reprice(
                gh["GH" + str(n)],
                lambda v: v.change(
                    right=dict(method=4, first=first, second=(6 if first == 6 else 5))
                ),
            )
    return dict(**gh, **p)


def flip(src, k, plan, b, mode):
    """只翻转退出函数看到的当晚首名有无，不改变买单、其他日期、市场和报价。
    先按真实输入核对整账，再在同一个状态上算相反输入，以免后续持仓改变混入检验。
    """
    alt = src.t.code.copy()
    other = src.feed._replace(t=src.t._replace(code=alt))
    trace = {}

    def action(feed, p, i, *args):
        outcome = decisions.action(feed, p, i, *args)
        alt[i] = -1 if feed.t.code[i] >= 0 else 0
        test = decisions.action(other, p, i, *args)
        alt[i] = feed.t.code[i]
        trace[(i, int(p[19] > 0))] = int(outcome != test)
        return outcome

    fn = bounds.local(
        account.run, trade=bounds.local(account.trade.py_func, action=action)
    )
    old = account.run(src, plan, b, mode)
    got = fn(src, plan, b, mode)
    for x, y in zip(got, old, strict=True):
        np.testing.assert_allclose(x, y, atol=1e-10, rtol=0)
    changed = sum(trace.values())
    assert (changed > 0) == (k in pair.TAGS)
    np.testing.assert_array_equal(alt, src.t.code)
    return dict(
        tag=k,
        start=b,
        mode=mode,
        total=len(trace),
        changed=changed,
        left=sum(x for (_, side), x in trace.items() if not side),
    )


def split_test(src, k, plan, b, out):
    """按信号所在交易逐一关闭 80% 提前卖出资格。每个子集从空仓重走交易和现金。
    若退出延后使新触发出现，把新触发的信号加入枚举集合，直到所有组合都已覆盖。
    """
    original = account.run(src, plan, b)
    mute = c.reprice(plan, lambda v: v.change(right=dict(method=4, first=7)))
    target = account.run(src, mute, b)

    def early(result):
        y, r = result[1], result[3][:, 2]
        return {
            int(r[i, 0] - 1): int(y.index[i]) for i in np.flatnonzero(r[:, 18] == 5)
        }

    base = early(original)
    universe = set(base)
    while True:
        signals = sorted(universe)
        n = len(signals)
        assert 1 <= n <= 14
        rows = []
        logs = np.empty(1 << n)
        for bits in range(1 << n):
            # 起点为真实规则。位为 0 的持仓取消首份提前退出，余份和快侧不变。
            scenario = plan
            for j, s in enumerate(signals):
                if not (bits >> j) & 1:
                    modified = pair.active(mute, src, s)
                    scenario = c.override(
                        scenario, src.days[s], modified, src.days[s + 1]
                    )
            trial = account.run(src, scenario, b)
            if not bits:
                off = trial
            s0, days, *_ = trial
            logs[bits] = np.log1p(s0.gain)
            timings = early(trial)
            universe.update(timings)
            rows.append(
                dict(
                    tag=k,
                    start=b,
                    mask=bits,
                    n=n,
                    gain=s0.gain,
                    dd=s0.dd,
                    win=s0.win,
                    sharpe=s0.sharpe,
                    count=len(timings),
                    entry_changes=int(np.sum(days.buys != original[1].buys)),
                )
            )
        if len(universe) == n:
            break
    for x, y in zip(
        (off[0], off[1], off[3][:, :, [1, 2, 3]]),
        (target[0], target[1], target[3][:, :, [1, 2, 3]]),
        strict=True,
    ):
        np.testing.assert_allclose(x, y, rtol=0, atol=1e-9)
    assert abs(logs[-1] - np.log1p(original[0].gain)) < 1e-9
    out["subsets"].extend(rows)
    effect = 0.0
    for j, s in enumerate(signals):
        ix = 1 << j
        dx = sum(
            (logs[z + ix] - logs[z]) / (n * comb(n - 1, z.bit_count()))
            for z in range(1 << n)
            if not (z & ix)
        )
        effect += dx
        d = base.get(s, 0)
        other = src.names[src.t.code[src.lo(d)]] if d else ""
        sale = rows[-1 - ix]
        out["first_part"].append(
            dict(
                tag=k,
                start=b,
                signal=src.days[s],
                buy=src.days[s + 1],
                symbol=src.names[src.t.code[s]],
                index=j,
                trigger=d,
                next_name=other,
                delta=dx,
                alone=logs[-1] - logs[-1 - ix],
                omit_gain=sale["gain"],
                base=original[0].gain,
                off=target[0].gain,
                changed=sale["entry_changes"],
            )
        )
    np.testing.assert_allclose(logs[-1] - logs[0], effect, atol=1.0e-9, rtol=0)


def pressure(src, k, p, b, out):
    raw = account.run(src, p, b)
    slow = raw[3][:, 2, :]
    events = slow[:, 32]
    signals = np.unique(slow[events > 0, 0].astype(int) - 1)
    split = 0
    for s in np.unique(slow[slow[:, 1] > 0, 0]):
        mask = slow[:, 0] == s
        split += int(np.count_nonzero(mask & (slow[:, 2] > 0)) >= 2)
    variants = {
        "full": p,
        "off_slow": c.reprice(p, lambda v: v.change(right=dict(style=0))),
        "off_fast": c.reprice(p, lambda v: v.change(left=dict(style=0))),
        "off_both": c.reprice(p, ablate.off),
        "equal": c.reprice(p, ablate.even),
        "no_split": c.reprice(p, ablate.whole),
    }
    for name, pl in variants.items():
        stat = account.run(src, pl, b)[0]
        out["changes"].append(dict(tag=k, start=b, change=name, **stat.to_dict()))
    off = account.run(src, variants["off_slow"], b)
    for s in signals:
        rule = pair.active(p, src, s)
        without = rule.change(right=dict(style=0))
        q = c.override(p, src.days[s], without, src.days[s + 1])
        stat, t, _, _ = account.run(src, q, b)
        at = np.flatnonzero((slow[:, 0] == s + 1) & (events > 0))
        np.testing.assert_allclose(
            t.nav.iloc[: at[0] + 1], raw[1].nav.iloc[: at[0] + 1], rtol=0, atol=1e-10
        )
        out["slow_events"].append(
            dict(
                tag=k,
                start=b,
                signal=src.days[s],
                buy=src.days[s + 1],
                symbol=src.names[src.t.code[s]],
                first=t.index[at[0]],
                nights=int(len(at)),
                base=raw[0].gain,
                omit=stat.gain,
                log_diff=np.log1p(raw[0].gain) - np.log1p(stat.gain),
                changed=int(np.sum(raw[1].buys != t.buys)),
            )
        )
    out["slow"].append(
        dict(
            tag=k,
            start=b,
            nights=int(events.sum()),
            events=len(signals),
            different_days=split,
            gain=raw[0].gain,
            off=off[0].gain,
            dd=raw[0].dd,
            dd0=off[0].dd,
            log_diff=np.log1p(raw[0].gain) - np.log1p(off[0].gain),
        )
    )
    for m in (
        "matched",
        "five",
        "fiveKnown",
        "late",
        "joint_late",
        "hard",
        "hard_late",
        "floor",
        "strictOpen",
    ):
        v = account.run(src, p, b, m)[0]
        out["stress"].append(dict(tag=k, start=b, mode=m, **v.to_dict()))
    for amt in [-5, -1, 1, 5]:
        v = account.run(sensitivity.alter(src, amt), p, b)[0]
        out["stress"].append(dict(tag=k, start=b, mode=f"M{amt:+}", **v.to_dict()))


def study(data, raw, config):
    grid.check()
    src = c.strict(data)
    q = auctionproof.quotes(data)[0]
    new = variants(src, config)
    old = c.base(src)
    out = c.collection()
    for b in (FIRST, DIRECT):
        for k, p in {**old, **new}.items():
            info = dict(tag=k, start=b)
            if k in old:
                stat, y, _, _ = c.simulate(src, k, p, b)
                g = c.derive(y)
            else:
                stat, g, t = ledger.details(src, p, raw, b)
                for key in ("deals", "orders", "states", "triggers", "nav"):
                    out[key].append(t[key].assign(**info))
                for mode in ("matched", "joint_late"):
                    out["flip"].append(flip(src, k, p, b, mode))
                    out["oracle"].append(
                        dict(**info, mode=mode, **c.verify(src, k, p, raw, b, mode))
                    )
                    out["prefix"].append(
                        dict(**info, mode=mode, **integrity.prefix(src, p, mode, b))
                    )
                proof, ev, _ = execution.proof(src, raw, q, g, t)
                out["proof"].append(dict(**info, **proof))
                out["evidence"].append(ev.assign(**info))
                for r in accounts.risk(g, verify=True):
                    out["risk"].append(dict(**info, **r))
                pressure(src, k, p, b, out)
                if k in pair.TAGS:
                    split_test(src, k, p, b, out)
            out["summary"].append(performance.note(stat, g, **info))
            out["annual"].extend(ledger.annual(k, g, start=b))
        print("逐日和卖单", b, flush=True)
    more = c.collection()
    for b in (FIRST, DIRECT):
        for degree in (1, 2, 3):
            omission.missing(src, b, {"L45_U": old["L45_U"], **new}, more, degree)
            print("共同漏单", b, degree, flush=True)
    out.update({"miss_" + k: v for k, v in more.items()})
    prices = c.collection()
    for b in (FIRST, DIRECT):
        for k, p in {**old, **new}.items():
            for mark in ("same", "all", "bound_late"):
                bounds.replay(src, raw, b, k, p, mark, prices)
    out.update({"price_" + k: v for k, v in prices.items()})
    result = c.join(out)
    check = result["price_summary"]
    b0 = check[check.bound == "same"].merge(result["summary"], on=["tag", "start"])
    np.testing.assert_allclose(b0.gain_x, b0.gain_y, rtol=0, atol=1e-9)
    assert result["flip"].left.sum() == 0
    return result

"""事后压力，非选股输入。不删交易，枚举至多三笔信号退回较简单的管理规则。"""

from __future__ import annotations

from hashlib import sha256

import numpy as np
from numba import njit, prange

from research.rotation_v4_20261220.inputs import Feed

from .. import ablate, account, bounds, omission, pair, repriced, rules
from .. import common as c
from ..account import trade as calculate
from ..inputs import DIRECT, FIRST
from . import grid


@njit(parallel=True, cache=True)
def run_cases(t, signals, book, w, lo, events, before, after, faults, summary):
    no1 = np.empty((0, 0))
    no2 = np.empty((0, 0, 0))
    trace = np.empty(0)
    for j in prange(len(events)):
        use = before.copy()
        for s in events[j]:
            use[s] = after[s]
        calculate(
            Feed(t, signals[0], signals[1], signals[2], signals[3], signals[4]),
            book,
            w,
            use,
            lo,
            len(t.day),
            0,
            0,
            faults,
            summary[j],
            no1,
            no2,
            no2,
            trace,
        )


def compare_case(src, p, start, fallback, idx, buf, nav, simulate):
    # 用单次信号覆写接口另算，验证批量索引没有污染后一天、之前的现金或已持仓的定价。
    current = p
    for s in idx:
        cold = pair.active(fallback, src, s)
        current = c.override(current, src.days[s], cold, src.days[s + 1])
    s, daily, *_ = simulate(src, current, start)
    np.testing.assert_allclose(s.to_numpy(), buf, atol=1e-9, rtol=0)
    prefix = src.days[idx[0]]
    old = nav.loc[:prefix, "nav"]
    np.testing.assert_array_equal(old, daily.loc[:prefix, "nav"])


def minute_tools(src, raw):
    # 只替换撮合模型。批量账户在原始分钟数组上取第一根穿价的上界或下界。
    # 最差路径再按另一份逐日 Python 实现逐笔匹配，含缺分钟不作盘中推定。
    tape = repriced.extended(src, raw)
    solve = njit(bounds.local(calculate.py_func, match=repriced.clip))
    test = njit(parallel=True)(bounds.local(run_cases.py_func, calculate=solve))

    def quote(t, i, stock, mode, buy, bp, fail, restriction):
        q, x = account.match(t, i, stock, mode, buy, bp, fail, restriction)
        if x <= 0:
            return q, x
        op = t.bars[i, stock, 1]
        if t.bars[i, stock, 12] and (op < q if buy else op > q):
            return q, x
        prices = raw.get(f"{src.names[stock]}_{t.day[i]}")
        if prices is None:
            return q, 0
        valid = prices[:, 3] < q if buy else prices[:, 2] > q
        if not valid.any():
            return q, 0
        first = prices[valid][0]
        return q, min(q, int(first[2])) if buy else max(q, int(first[3]))

    run = bounds.local(account.run, trade=bounds.local(calculate.py_func, match=quote))
    return tape, test, run


def replay(data, raw=None):
    grid.check()
    # 档位均为前述锁定规则。只复用两个 GH 的快侧或 N45 试验已经有的时钟。
    src = c.strict(data)
    gh = pair.read(src)
    if raw is not None:
        tape, test, run = minute_tools(src, raw)
    else:
        tape, test, run = src.t, run_cases, account.run
    plans = {
        **gh,
        "D6_45": c.reprice(
            gh["GH45"], lambda x: x.change(right=dict(method=4, first=6, second=6))
        ),
        "D7_45": c.reprice(
            gh["GH45"], lambda x: x.change(right=dict(method=4, first=7))
        ),
    }
    base = c.base(src)
    bag = c.collection()
    for start in (DIRECT, FIRST):
        cards = omission.cards(src, start) - 1
        choices = [
            np.ascontiguousarray(omission.rows(cards, n)[:, :, 0]) for n in range(1, 4)
        ]
        if raw is None:
            l45 = c.stats(src, "L45_U", base["L45_U"], start)
            v4 = c.stats(src, "v4", base["v4"], start)
        else:
            ref = c.collection()
            for key in ("L45_U", "v4"):
                bounds.replay(src, raw, start, key, base[key], "all", ref)
            rows = c.join(ref)["summary"].set_index("tag")
            l45, v4 = rows.loc["L45_U"], rows.loc["v4"]
        for k, plan in plans.items():
            left, a = rules.book(src.t, plan)
            normal, y, *_ = run(src, plan, start)
            fallback = {
                "off": c.reprice(plan, ablate.off),
                "half": c.reprice(plan, ablate.even),
                "C45": rules.C45,
            }
            if k == "GH45":
                fallback["gentle"] = gh["GH40"]
                fallback["both"] = c.reprice(plan, lambda p: ablate.off(ablate.even(p)))
            for name, alt in fallback.items():
                other, b = rules.book(src.t, alt)
                b += len(left)
                ps, w = account.split(np.vstack([left, other]))
                initial = run(src, alt, start)[0]
                for n, events in enumerate(choices, 1):
                    mat = np.empty((len(events), account.NSTAT))
                    test(
                        tape,
                        src.feed[1:],
                        ps,
                        w,
                        src.lo(start),
                        events,
                        a,
                        b,
                        account.faults(src.t),
                        mat,
                    )
                    assert np.isfinite(mat).all() and not np.any(mat[:, 13:15])
                    gain = mat[:, 0]
                    j = int(np.argmin(gain))
                    indices = {
                        0,
                        j,
                        len(gain) - 1,
                        int(mat[:, 1].argmax()),
                        int(mat[:, 4].argmin()),
                    }
                    for batch in sorted(indices):
                        compare_case(
                            src, plan, start, alt, events[batch], mat[batch], y, run
                        )
                    action = events[j]
                    changed = abs(gain - normal.gain) > 1.0e-9
                    meta = dict(start=start, tag=k, rule=name, degree=n)
                    bag["sensitivity"].append(
                        dict(
                            **meta,
                            cases=len(events),
                            changed=int(changed.sum()),
                            raw=normal.gain,
                            full=initial.gain,
                            base=l45.gain,
                            low=gain[j],
                            dd=mat[j, 1],
                            win=mat[j, 2],
                            sharpe=mat[j, 4],
                            worst_dd=mat[:, 1].max(),
                            worst_sharpe=mat[:, 4].min(),
                            still_wins=int((gain > l45.gain + 1e-9).sum()),
                            lose_to_v4=int((gain < v4.gain - 1e-9).sum()),
                            best=gain.max(),
                            low_log=np.log1p(normal.gain) - np.log1p(gain[j]),
                            signals=" ".join(map(str, src.days[action])),
                            symbols=" ".join(src.names[src.t.code[action]]),
                            digest=sha256(
                                np.rint(mat * 1.0e8).astype("<i8").tobytes()
                            ).hexdigest(),
                        )
                    )
                    if n == 1:
                        for sig, row in zip(cards, mat, strict=True):
                            bag["single"].append(
                                dict(
                                    **meta,
                                    signal=src.days[sig],
                                    symbol=src.names[src.t.code[sig]],
                                    base=normal.gain,
                                    change=row[0] - normal.gain,
                                    **dict(zip(account.FIELDS, row, strict=True)),
                                )
                            )
                print("替换少数决策", start, k, name, flush=True)
    out = c.join(bag)
    assert out["sensitivity"].groupby("start").size().eq(42).all()
    return out

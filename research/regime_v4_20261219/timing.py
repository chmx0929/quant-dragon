"""可见信息和订单时钟测试。未来日期从交易日数组和报价存储中同时截去。"""

from __future__ import annotations
import numpy as np
import pandas as pd
from .inputs import Inputs, Quotes
from .engine import run, simulate, SID, CAP, NORMAL, LOW, WINDOW, HOLD, TRAIL
from .revisit import full_book, Recheck
from .nested import all_plans, fixed
from .validation import prepare, persist, ASSUME
from .proof import canonical


def trim(x, stop):
    last = int(x.bars.sessions.searchsorted(x.days[stop - 1])) + 1
    n = int(x.ids[:stop].max()) + 1
    return Inputs(
        x.days[:stop],
        x.frame.iloc[:stop].copy(),
        x.ids[:stop],
        x.stocks[:n],
        x.features[:n],
        Quotes(x.bars.values[:last], x.bars.index[:n], x.bars.sessions[:last]),
    )


def test_signal(b, early):
    x = b.x
    schedules = {**prepare(b, True), **all_plans(b, False)}
    check = set(np.flatnonzero(np.diff(x.days // 1000000) != 0) + 1)
    check.update([4, 5, 19, 20, 59, 60, 61, 120, 242, 480, 719, 900, len(x.days) - 1])
    check.update(np.arange(110, len(x.days), 97).tolist())
    check.update((np.flatnonzero(np.diff(x.days // 10000) != 0) + 1).tolist())
    for stop in sorted(check):
        reduced = Recheck(trim(x, stop))
        seen = {**prepare(reduced, True, verify=False), **all_plans(reduced, False)}
        assert set(seen) == set(schedules)
        for label, path in seen.items():
            np.testing.assert_array_equal(
                path, schedules[label][:stop], err_msg=f"{label}/{stop}"
            )
        for f, g in zip(b.observed, reduced.observed):
            pd.testing.assert_frame_equal(
                f[f.end < stop].reset_index(drop=True), g, check_dtype=False
            )
        np.testing.assert_array_equal(seen["L50H"], canonical(reduced.x))
    print("信号前缀", early, len(check), len(schedules), flush=True)
    return dict(
        check="signal",
        early=early,
        replays=len(check) * len(schedules),
        rows=sum(check) * len(schedules),
        mismatch=0,
    )


def test_ledger(b, early):
    x = b.x
    summary = []
    for code in ("V4", "L50H", "L50", "H12"):
        plan = b.plan(fixed()[code])
        for mode in (0, 1):
            complete = run(x.days, x.bars, plan, 0, len(x.days), mode, 0.0, True)[-1]
            for stop in range(1, len(x.days) + 1):
                last = int(x.bars.sessions.searchsorted(x.days[stop - 1])) + 1
                view = Quotes(
                    x.bars.values[:last], x.bars.index, x.bars.sessions[:last]
                )
                short = run(x.days[:stop], view, plan[:stop], 0, stop, mode, 0.0, True)[
                    -1
                ]
                assert np.array_equal(complete[:stop], short), (
                    x.days[stop - 1],
                    mode,
                    code,
                )
            summary.append(
                dict(
                    check="ledger",
                    early=early,
                    code=code,
                    mode=ASSUME[mode],
                    replays=len(x.days),
                    rows=len(x.days) * (len(x.days) + 1) // 2,
                    mismatch=0,
                )
            )
        print("结算前缀", early, code, len(x.days), flush=True)
    return summary


def test_halt(b):
    # 该策略仅用于测试长停牌。实际 v4 未安排此笔交易。
    p = b.plan({"pool": {"A": [1, 45, 50]}})
    f = simulate(b.x, p)
    trade = f.loc[20180522:20181112]
    assert b.x.stocks[abs(int(trade.id.iat[0]))] == "601118.SH"
    assert (
        trade.bought.sum()
        == trade.sold.sum()
        == trade.bought.iat[0]
        == trade.sold.iat[-1]
        == 1
    )
    assert (trade.held.iloc[:-1] == 1).all() and trade.order.iloc[:-1].sum() == 0
    assert trade.deferred.sum() == 111 and trade.deferred.loc[20181109] == 1
    return dict(check="long_halt", early=False, replays=1, rows=len(trade), mismatch=0)


def test_clock():
    days = np.arange(20260302, 20260307, dtype=np.int32)
    ticks = np.zeros((5, 1, 15), float)
    tape = Quotes(ticks, np.array([[-1, -1], [0, 0]], dtype="i4"), days)
    p = np.zeros((5, 11))
    p[0, [SID, CAP, NORMAL, LOW, WINDOW, HOLD, TRAIL]] = [-1, 0, 0.5, 0.25, 12, 4, 3]
    # 信号，买入即收盘触发回撤，次日封死，第三日停牌，第四日跌停打开。
    ticks[1, 0] = [1000, 1000, 1010, 950, 955, 1100, 900, 1, 9.55, 1, 1, 1, 1, 10, 0]
    ticks[2, 0] = [955, 860, 860, 860, 860, 1051, 860, 1, 8.6, 1, 0, 1, 1, 8.6, 0]
    ticks[3, 0, 8] = 8.6
    ticks[4, 0] = [860, 774, 800, 774, 800, 946, 774, 1, 8.0, 1, 0, 1, 1, 7.74, 0]

    def replay(mode=0):
        return run(days, tape, p, 0, len(days), mode, 0.0, True)[-1]

    v = replay()
    assert v[1, 11] == 999 and v[1, 12] == 2 and v[1, 3] == 0 and v[1, 10] == 1
    assert v[2:4, 19].sum() == 2 and v[4, 3] == 1 and abs(v[4, 14] - 7.74) < 1e-10
    assert replay(4)[-1, 6] == 1
    ticks[1, 0, 3:5] = 999
    ticks[1, 0, 8] = 9.99
    assert replay()[:, 10].sum() == 0
    ticks[1, 0, 3] = 998
    assert replay()[:, 10].sum() == 1
    ticks[1, 0, 9] = 0
    assert replay()[:, 10].sum() == 0
    ticks[1, 0, 9] = 1
    ticks[1, 0, 8] = np.nan
    try:
        replay()
    except ValueError as exc:
        assert "盯市" in str(exc)
    else:
        raise AssertionError("估值中断未阻断")
    return dict(check="order_clock", early=False, replays=6, rows=26, mismatch=0)


def main():
    rows = [test_clock()]
    for early in (False, True):
        b = full_book(early)
        if not early:
            rows.append(test_halt(b))
        rows.append(test_signal(b, early))
        rows.extend(test_ledger(b, early))
    persist("timing", rows)


if __name__ == "__main__":
    main()

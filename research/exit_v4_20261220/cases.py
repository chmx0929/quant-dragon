"""只在内存构造极端边界，与真实绩效样本完全分开。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.multi_v4_20261220.engine import fill
from research.multi_v4_20261220.universe import Tape

from . import design as d
from . import engine as e


def path(n, signals=(0,)):
    days = (
        pd.bdate_range("2025-03-03", periods=n)
        .strftime("%Y%m%d")
        .astype(int)
        .to_numpy()
    )
    code = np.full(n, -1, np.int32)
    code[list(signals)] = 0
    flag = np.ones(n, bool)
    bars = np.zeros((n, 2, 15))
    bars[:, :, :13] = np.array(
        [1000, 970, 1040, 950, 980, 1100, 900, 1.0, 9.80, 1.0, 1.0, 1.0, 1.0]
    )
    return Tape(
        days,
        code,
        np.zeros(n, np.int32),
        flag,
        ~flag,
        ~flag,
        np.ones((1, len(d.ARMS), n)),
        np.ones((2, n, 2)),
        bars,
        np.full((n, 2, 8), -1, np.int32),
    )


def open_price(t, i, price):
    row = t.bars[i, 0]
    row[1] = price
    row[2] = max(row[2], price)
    row[3] = min(row[3], price)


def verify():
    results = []

    def done(case):
        results.append(dict(test=case, assertions_passed=1))

    t = path(10)
    standard = d.Leg(0, life=2, first=50, day1=1, lift=0, wait=0)
    p = d.Pair(standard, standard._replace(arm=1))
    # 边界必须穿过一分，买单最高整分 994，对 1000 的 99.5% 严格小于。
    row = t.bars[1, 0].copy()
    depth = t.depth[1, 0]
    row[1] = 1000
    row[3] = 994
    assert fill(row, depth, t.day[1], 0, True, 50, False) == (994, 0)
    row[3] = 993
    assert fill(row, depth, t.day[1], 0, True, 50, False) == (994, 994)
    row[2] = 1004
    assert fill(row, depth, t.day[1], 0, False, 40, False) == (1004, 0)
    row[2] = 1005
    assert fill(row, depth, t.day[1], 0, False, 40, False) == (1004, 1004)
    done("strict_tick")
    # 买日触发半仓，下一交易日首次卖。余单只按剩余单位计算。
    open_price(t, 2, 1010)
    open_price(t, 3, 908)
    g, _, x, _ = e.view(t, p)
    assert x[1, 7] and x[1, 14] and not x[1, 21] and x[2, 22] == 0.5 and x[3, 22] == 0.5
    assert list(g.sold[:4]) == [0, 0, 0, 1] and g.won.sum() == 0
    assert np.isclose(g.release.sum() / g.used.sum(), (1010.0 + 908.0) / (2 * 970))
    done("T1_and_weighted_loss")
    # 同日两份买单有一侧提前清仓；后续同股不得开单，异股可用空出的那侧。
    t = path(9, (0, 2, 3))
    t.code[3] = 1
    p1 = d.Pair(d.Leg(0, life=1, wait=0), d.Leg(1, life=4, wait=0))
    g, _, x, y = e.view(t, p1)
    assert x[2, 15] == 3 and x[2, 6] == 0 and x[3, 6] == 1 and y[3, 5] == 1
    assert g.held.max() == 2 and g.loc[t.day[5], "sold"] == 2
    done("other_wallet_block")
    # 首次卖出日封死跌停，次日停牌，随后两批可以在同一日成交且不能重复计胜。
    t = path(8)
    t.bars[2, 0, 1:5] = 900
    t.bars[2, 0, 8] = 9.0
    t.bars[3, 0, 1:5] = 0
    t.bars[3, 0, 8] = 9.0
    g, _, x, _ = e.view(t, p)
    assert x[2, 8] and x[3, 8] and not x[2:4, 21].any()
    assert x[4, 22] == 1.0 and x[4, 25] and x[4, 27] and g.sold.sum() == 1
    done("floor_and_suspension")
    # 曾经 ST 或风险不合格的状态由晨核可申报字段决定，不买第二名。
    t = path(6)
    t.bars[1, 0, 9] = 0.0
    g, _, x, _ = e.view(t, p)
    assert g.orders.sum() == 2 and not g.bought.any() and g.nav.eq(1.0).all()
    done("morning_block")
    # 期限按交易时钟，卖出期间除权变动不改变实际持有权益。
    t = path(7)
    t.bars[3, 0, :7] *= 0.5
    t.bars[3, 0, 7] = 2.0
    g, _, x, _ = e.view(t, p)
    assert abs(g.nav.iloc[-1] - 1.0) < 1.0e-11 and x[3, 27] == 485
    done("adjusted_units")
    # 一批已经到期且使用提价，另一批后来按下限先成交时，原批状态不能被撤回。
    t = path(8)
    p2 = standard._replace(lift=40, wait=2, time_lift=1, life=4, stop=3)
    t.bars[2, 0, [2, 3, 4, 8]] = [985, 930, 930, 9.30]
    t.bars[3, 0, 2] = 995
    g, _, x, _ = e.view(t, d.Pair(p2, p2))
    assert (
        x[2, 31] == 1004
        and not x[2, 25]
        and x[2, 30] == 3
        and x[3, 27] > 0
        and x[3, 25] == 0
    )
    assert x[4, 31] == 900 and x[4, 25] > 0 and x[4, 22] == 0.5 and g.sold.sum() == 1
    done("pending_before_stop")
    # 未满 12 笔时无反馈，每笔的前半盈利、后半亏损、合计小亏。
    t = path(53, range(0, 52, 4))
    for i in range(13):
        open_price(t, i * 4 + 2, 1010)
        open_price(t, i * 4 + 3, 908)
    g, _, x, _ = e.view(t, p)
    np.testing.assert_allclose(x[np.arange(0, 48, 4), 9], 0.5)
    assert x[48, 9] == 0.25 and g.sold.sum() == 13
    t.leg[48] = 1
    assert e.view(t, p)[2][48, 9] == 0.5
    done("completed_last12_by_branch")
    # 参数切换日前夕未成交计划，买入后按原持有期清算。不能改用新期限。
    t = path(9)
    g, _, x, _ = e.view(t, {0: p, int(t.day[1]): p1})
    assert not x[2, 3] and x[3, 3] == 1 and g.sold.sum() == 1
    done("switch_preserves_open_plan")
    t = path(2)
    g, _, x, _ = e.view(t, p)
    assert g.held.iloc[-1] == 1 and not g.sold.any() and x[-1, 14]
    done("open_end_mark_only")
    t = path(5)
    t.bars[1, 0, 12] = 0
    assert not e.view(t, p, mode="joint")[0].bought.any()
    assert e.view(t, p, mode="five")[0].bought.sum() == 1
    done("missing_minute_evidence")
    return pd.DataFrame(results)

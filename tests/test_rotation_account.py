"""合成行情覆盖信号、成交、复权和现金。无需项目的本地价格缓存。"""

from types import SimpleNamespace
import numpy as np
import pytest

from research.concept_roles.rotation import account, features, rules
from research.concept_roles.rotation.common import SIDE, COST
from research.p01.roles import allocation
from research.dashboard.role_lab import transaction


def prices():
    p = SimpleNamespace()
    shape = (6, 3)
    p.open = np.full(shape, 10.0)
    p.close = np.full(shape, 10.0)
    p.pre_close = np.full(shape, 10.0)
    p.factor = np.ones(shape)
    # 第 2 个下标为除权日，前后持有权益相同，参考昨收已由交易所调整。
    p.open[2:, 0] = p.close[2:, 0] = p.pre_close[2:, 0] = 5.0
    p.factor[2:, 0] = 2.0
    p.valid = np.ones(shape, bool)
    p.buy = p.valid.copy()
    p.sell = p.valid.copy()
    p.delisted = np.zeros(shape, bool)
    p.days = np.array([f"2023020{i}" for i in (1, 2, 3, 6, 7, 8)])
    p.pos = {v: i for i, v in enumerate(p.days)}
    p.codes = np.array(["600000.SH", "600001.SH", "600002.SH"])
    return p


def arrays(p):
    p.aopen = p.open * p.factor
    p.mark = p.adj = p.close * p.factor
    return features.prices(p)


def play(p, choices, slots=1, mode=0, wait=0, gap=1, cap=False):
    b = arrays(p)
    n = len(b)
    book = np.full((n, 3, 2), -1, np.int32)
    for day, names in enumerate(choices):
        book[day, : len(names), 0] = names
    trace = np.zeros((n, len(account.DAILY)))
    lots = np.full((n * slots, len(account.LOT)), -1.0)
    params = np.array([0, 0, gap, 0, slots, mode], np.int32)
    states = (
        b,
        np.ones((n, 1), bool),
        np.ones(n, np.int32),
        np.full(n, 2023, np.int32),
        np.array(rules.GAPS, np.int32),
        np.array(rules.TIMEOUT, np.int32),
    )
    row, count = account.simulate(
        book,
        params,
        states,
        np.zeros((1, 3), np.int32),
        np.ones((1, n)),
        np.zeros((n, 3), bool),
        0,
        n,
        SIDE,
        True,
        trace,
        lots,
        cap,
        wait,
        1.0,
        False,
    )
    return (
        SimpleNamespace(**dict(zip(account.FIELDS, row))),
        SimpleNamespace(**dict(zip(account.DAILY, trace.T))),
        SimpleNamespace(**dict(zip(account.LOT, lots[:count].T))),
    )


def test_unadjusted_open_and_per_day_factor_separation():
    p = prices()
    r, d, o = play(p, [[0]])
    assert r.total == pytest.approx(-COST)
    assert r.closed == 1 and r.wins == 0
    assert (
        o.signal[0] == 0
        and o.entry[0] == 1
        and o.exit_signal[0] == 1
        and o.exit[0] == 2
    )
    assert d.nav[1] == pytest.approx(SIDE)
    assert d.nav[2] == pytest.approx(1 - COST)
    # 未来因子对旧入场、数量和首日盯市均无影响。
    p.factor[4:, 0] = 5
    assert play(p, [[0]])[0].total == r.total


@pytest.mark.parametrize("gap,expected", [(10.29, 1), (10.30, 0), (10.31, 0)])
def test_strict_open_threshold_without_substitution(gap, expected):
    p = prices()
    p.open[1, 0] = gap
    r, d, o = play(p, [[0, 1, 2]])
    assert len(o.j) == 1 and o.j[0] == 0 and r.closed == expected
    assert d.missed[1] == 1 - expected and d.buys[1] == expected


def test_sell_at_first_unblocked_open_does_not_free_slots_in_advance():
    p = prices()
    p.sell[2:4, 0] = False
    r, d, o = play(p, [[0], [1], [1], [1], [1]])
    assert d.positions.tolist() == [0, 1, 1, 1, 0, 1]
    assert d.pending.tolist() == [0, 1, 1, 1, 0, 1]
    assert r.blocked_sell == 2 and r.opened == 1
    assert o.signal.tolist() == [0, 4] and o.entry.tolist() == [1, 5]
    assert o.exit_signal[0] == 1 and o.exit[0] == 4
    assert d.nav[-1] == pytest.approx(SIDE**3)


def test_halt_before_delisting_is_writeoff_not_fictitious_sale():
    p = prices()
    p.valid[2:, 0] = False
    p.sell[2:, 0] = False
    p.delisted[4:, 0] = True
    r, d, o = play(p, [[0]], mode=3)
    assert o.exit_signal[0] == 2 and o.exit[0] == 4 and o.reason[0] == 10
    assert o.value[0] == 0 and r.total == -1 and r.dd == 1
    assert r.wins == 0 and r.closed == 1 and d.positions[-1] == 0


def test_reserved_budget_not_used_twice_while_waiting():
    p = prices()
    r, d, o = play(p, [[0, 0], [1], [2]], slots=2, mode=3, wait=1)
    np.testing.assert_allclose(o.spent, [0.5, 0.5])
    assert d.bids.tolist() == [1, 1, 0, 0, 0, 0]
    assert d.buys.tolist() == [0, 0, 1, 1, 0, 0]
    assert np.min(d.cash) >= -1e-10 and r.opened == 2
    p.buy[2, 0] = False
    r, d, o = play(p, [[0], [1], [2]], slots=2, mode=3, wait=1)
    assert d.bids[2] == 1 and o.entry[0] == -1 and d.cash[2] == 1


def test_two_slot_account_uses_rank_order_existing_cash_and_excludes_own():
    p = prices()
    bars = arrays(p)[:, :, [0, 1, 2, 3, 8]]
    bars[1, 1, 4] = 300
    dates = np.full((5, 1, 48), len(p.days))
    dates[0, 0, 19] = 1
    rel = np.full((5, 3), -1)
    x = SimpleNamespace(
        p=p,
        items=[bars],
        cue=dates,
        cause=np.full_like(dates, 4),
        rows=[dict(sector="s") for _ in range(5)],
        obs=SimpleNamespace(rel=rel),
    )
    choices = [[(0, 0), (1, 1)], [(2, 0), (3, 1), (4, 2)], [], [], [], []]
    q = allocation.run(x, "linked", choices, 2, 1.0, 0, 6)
    assert list(q.orders.code) == [p.codes[0], p.codes[1], p.codes[1]]
    assert q.orders.status.tolist() == ["已平仓", "未成交", "持有"]
    assert q.nav.positions.tolist() == [0, 1, 1, 1, 1, 1]
    assert q.nav.missed[1] == 1 and q.nav.buys[2] == 1
    assert q.orders.spent[2] == pytest.approx((0.5 + 0.5 * SIDE) / 2)
    assert q.nav.cash.min() >= 0
    assert q.nav.nav.iloc[-1] == pytest.approx(
        0.5 * (1 - COST) + 0.5 - q.orders.spent[2] * (1 - SIDE)
    )
    assert (
        allocation.run(x, "linked", choices, 2, 1.0, 0, 6, diversify=True).nav.bids[0]
        == 1
    )


def test_dashboard_validates_factor_and_rejects_future_confirmation():
    p = prices()
    quotes = SimpleNamespace(
        days=p.pos, codes={p.codes[0]: 0}, open=p.open, factor=p.factor
    )
    trade = dict(
        signal=p.days[0],
        group_date="",
        confirmed=p.days[0],
        code=p.codes[0],
        status="已平仓",
        entry=p.days[1],
        exit_signal=p.days[1],
        exit=p.days[2],
        entry_raw=10.0,
        exit_raw=5.0,
        entry_factor=1.0,
        exit_factor=2.0,
        reason="P01到期",
        net=-COST,
    )
    transaction(trade, quotes, COST)
    with pytest.raises(ValueError, match="时序"):
        transaction(dict(trade, group_date=p.days[1]), quotes, COST)
    with pytest.raises(ValueError):
        transaction(dict(trade, exit_factor=1.0), quotes, COST)

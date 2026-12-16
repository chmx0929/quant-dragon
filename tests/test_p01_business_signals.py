"""独立观察与真实持有分离，截点、门槛、组合执行及局部重算的正反例。"""

import numpy as np
import pytest
from research.p01.business_grid.discovery import (
    signal_history as sh,
    signal_ranks as sr,
    signal_kernel as sk,
    signal_transfer as st,
    signal_variants as sv,
    signal_switch as sw,
    bank,
    rank_train as tr,
)


def test_observation_unclosed_does_not_use_final_value():
    p = np.zeros((1, 7), np.int16)
    s = np.array([[5, 4, 5, -1, -1, -1, -1]], np.int16)
    cost = np.array([[10.0, 11.0, 12.0, 0.0, 0.0, 0.0, 0.0]])
    ret = np.array([[3.0, 0.5, 1.0, 1.0, 1.0, 1.0, 1.0]])
    mark = np.arange(10.0, 17.0)[:, None]
    before = sh.measure(p, s, cost, ret, mark, 0, np.array([3, 4, 5]), np.array([0]))[
        :, 0, 0
    ]
    assert np.array_equal(before[:, :3], [[3, 0, 0], [3, 1, 0], [3, 3, 1]])
    assert np.isclose(before[0, 6], np.sum(13.0 / cost[0, :3] - 1.0))
    ret[:, [0, 2]] = 0
    shadow = sh.measure(p, s, cost, ret, mark, 0, np.array([3, 4, 5]), np.array([0]))[
        :, 0, 0
    ]
    assert np.array_equal(before[:2], shadow[:2])
    assert not np.array_equal(before[2], shadow[2])


def test_signal_day_boundary_and_period_exhaustion():
    p = np.zeros((1, 7), np.int16)
    s = np.array([[2, 3, 4, 5, 6, -1, -1]], np.int16)
    q = sh.measure(
        p,
        s,
        np.ones_like(p, dtype=float),
        np.ones_like(p, dtype=float),
        np.ones((7, 1)),
        7,
        np.array([6, 7, 8, 9, 12, 13, 16, 17]),
        np.array([4, 0]),
    )
    assert q[:, 0, 0, 0].astype(int).tolist() == [0, 0, 1, 2, 3, 2, 0, 0]
    assert q[:, 1, 0, 1].astype(int).tolist() == [0, 0, 0, 1, 4, 5, 5, 5]


def test_concurrent_exits_in_prior_day_gate():
    s = np.array([[6, 5, 6, 5, 7, 7, -1, -1, -1]], np.int16)
    r = np.array([[0.9, 0.8, 1.1, 1.0, 1.1, 1.2, 0, 0, 0]])
    flags = sh.last_results(s, r, np.array([[2, 2], [2, 1], [3, 2], [0, 0]]))
    assert flags[0, 0].tolist() == [True] * 6 + [False, False, True]
    assert flags[1, 0].tolist() == [True] * 6 + [False, True, True]
    assert flags[2, 0].tolist() == [True] * 7 + [False, True]
    assert flags[3, 0].all()


def test_current_calendar_first_decision_and_quarter_update():
    days = np.array(
        [
            "20220104",
            "20220128",
            "20220207",
            "20220228",
            "20220301",
            "20220331",
            "20220401",
        ]
    )
    pts, cuts = sh.dates(days, 19, "每月")
    assert pts.tolist() == [0, 1, 3, 5]
    assert cuts.tolist() == [18, 20, 22, 24]
    assert sr.clock(days, pts, True)[1].tolist() == [0, 0, 0, 0, 0, 3, 3]


def test_rank_and_positive_share_zero_and_exact_tie():
    v = np.zeros((len(sh.WINDOWS), 3, 16, len(sh.STATS)))
    assert (sr.make(v) == sr.INVALID).all()
    tags = np.array([3, 6, 4, 3, 3, 3])
    group = np.array([0, 0, 2, 3, 4, 1])
    scores = np.array([[0.5, 0.5, 0.51, 0.5, 0.49, sr.INVALID], [sr.INVALID] * 6])
    q, u = sr.nominate(scores, group, tags)
    assert q[0, 0].tolist() == [2, 0, 3, 4] and q[0, 1].tolist() == [0, 3, 4, -1]
    assert u[0, 0].tolist() == [5, 5] and u[0, 1].tolist() == [4, 4]
    assert (q[1] == -1).all()
    for bit in (0, 1):
        raw, positive = sv.nomination(scores[None], group, tags, np.array([bit]))
        assert np.array_equal(raw[0], q[:, bit])
        assert np.array_equal(positive[0], u[:, bit])


def test_close_priority_no_morning_replacement_and_exit_after_next_open():
    picks = np.array([[0, 0, -1, 0, -1, -1], [1, 1, 1, 1, 1, 1]], np.int16)
    sold = np.array([[-1, 4, -1, -1, -1, -1], [2, 3, 4, 5, 6, -1]], np.int16)
    prices = np.array(
        [[10.0, 1.0], [10.0, 2.0], [8.0, 8.0], [7.0, 10.0], [12.0, 20.0], [8.0, 30.0]]
    )
    clock = np.zeros((1, 6), np.int16)
    pairs = np.array([[[0, 1, -1, -1]]], np.int16)
    gates = np.ones((1, 2, 6), bool)
    markets = np.ones((6, 18), bool)
    ids, ready = sk.schedule(
        0, clock, pairs, np.array([[[4, 1]]]), gates, picks, markets, 0
    )
    winner, large = sk.deploy(ids, ready, markets, 4)
    assert winner.tolist() == [0, 0, 1, 0, 1, 1]
    assert not ready.any()
    # 首日拒买，次日新计划成交，持有日至卖出日。最后一天仍有未平仓。
    out = sk.metrics(winner, large, picks, sold, prices, prices, 0)
    assert np.allclose(out, [1, 1, 1.5, 1 - 7 / 8])


@pytest.mark.parametrize("seed", [42, 1729, 202612])
def test_grid_route_and_trade_equivalence(seed):
    rng = np.random.default_rng(seed)
    t = 32
    n = 8
    clocks = np.repeat(np.arange(4), t // 4)[None]
    leaders = rng.integers(-1, n, (2, 4, 4), dtype=np.int16)
    ratios = rng.integers(0, n, (2, 4, 2), dtype=np.int16)
    gates = rng.random((2, n, t)) > 0.3
    picks = rng.integers(-1, n, (n, t), dtype=np.int16)
    picks[:, -1] = -1
    sold = np.where(
        (picks >= 0) & (rng.random(picks.shape) > 0.1),
        np.arange(t)[None] + rng.integers(2, 7, picks.shape),
        -1,
    )
    opens = rng.random((t, n)) + 0.5
    mark = opens + rng.random((t, n)) * 0.3 - 0.2
    market = rng.random((t, 18)) > 0.5
    inputs = (clocks, leaders, ratios, gates, picks, sold, opens, mark, market)
    a, b = sk.schedule(0, clocks, leaders, ratios, gates, picks, market, 1)
    rows = []
    weight = []
    fast = []
    for policy in range(84):
        plan, large = sw.direct(inputs, 0, 1, policy)
        p, q = sk.deploy(a, b, market, policy)
        assert np.array_equal(plan, p) and np.array_equal(large, q)
        rows.append(p)
        weight.append(q)
        fast.append(sk.metrics(p, q, picks, sold, opens, mark, 3))
    report = bank.summarize(
        tr.simulate(np.array(rows), np.array(weight), picks, sold, opens, mark, 3, t)
    )
    assert np.allclose(report[bank.DAILY], np.array(fast), atol=1e-11)


def test_no_crossing_boundaries_in_neighbor_indices():
    for i in [0, st.N - 1, 891361, 1090275, 2977236]:
        choices = st.neighbors(i)
        assert (choices >= 0).all() and (choices < st.N).all()
        assert i not in choices and len(np.unique(choices)) == len(choices)
        a = np.array(np.unravel_index(i, st.DIM))
        b = np.array(np.unravel_index(choices, st.DIM)).T
        assert ((a != b).sum(axis=1) == 1).all()
        assert (a[[1, 5, 8]] == b[:, [1, 5, 8]]).all()

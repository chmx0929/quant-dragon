"""宽度切换、证据归属与规则投票的最小时间边界测试。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    activity_robust as ar,
    committee as committee,
    committee_review as vr,
    committee_ties as ties,
    displaced,
    guard_transfer as gt,
    observed_bull as ob,
    regime as rg,
    regime_extension as ext,
    specificity as sp,
    width_conditions as wc,
    width_pool as wp,
)


def market():
    close = np.full((8, 4), 7.01)
    # 历史恰好 7.01，第四天前二只超过均值，最后一只过去有停牌。
    close[4, :2] = 7.02
    close[3, 3] = np.nan
    close[4, 3] = 7.10
    return SimpleNamespace(
        close=close,
        ret=np.ones_like(close),
        factor=np.full_like(close, 1.2345),
        available=np.ones_like(close, bool),
        bounded=np.ones_like(close, bool),
        pos={str(i): i for i in range(8)},
    )


def test_breadth_excludes_equality_and_keeps_gaps_in_denominator():
    p = market()
    above, more = rg.breadth(p, ["4", "5"], 3)
    assert above.tolist() == [True, False] and more.tolist() == [True, False]
    p.close[4, 1] = 7.01
    above, more = rg.breadth(p, ["4"], 3)
    assert not above[0] and more[0]
    p.close[4, 0] = 7.01
    assert not rg.breadth(p, ["4"], 3)[1][0]


def test_breadth_uses_current_close_never_tomorrow():
    p = market()
    old = rg.breadth(p, ["4", "5"], 3)
    p.close[6:] = 13.17
    assert np.array_equal(old, rg.breadth(p, ["4", "5"], 3))
    p.close[4, 1] += 0.001
    with pytest.raises(ValueError, match="精度"):
        rg.breadth(p, ["4"], 3)


def test_discontinuous_market_day_is_rejected():
    with pytest.raises(ValueError, match="日期"):
        rg.breadth(market(), ["4", "6"], 3)


def test_width_share_comparison_is_strict_in_integer_basis_points():
    n = np.array([[49, 50, 51, 51]], dtype=np.int64)
    size = np.array([[100, 100, 100, 102]], dtype=np.int64)
    x = wc.conditions(n, size, [0, 100, -100], 0, 1, 1)
    assert x.tolist() == [
        [[True, True, False], [False, False, False], [True, True, False]]
    ]
    y = wc.conditions(n, size, [0], 1, 1, 2)
    assert y.tolist() == [[[True, True]]]


def test_relearned_signal_does_not_close_an_existing_trade():
    picks = np.array([[0, 0, 0, 0, 0]], np.int16)
    sold = np.array([[3, 4, 4, -1, -1]], np.int16)
    px = np.asarray([[3.0], [4.0], [5.0], [6.0], [2.0]])
    daily = np.array([(picks, sold)] * 3)
    nav, n, w = wc.observe(np.array([False, True, True, True, True]), daily, px, px)
    assert nav[0, 0].tolist() == [1, 1, 1.25, 1.5, 1.5]
    assert n[0, 0].tolist() == [0, 0, 0, 1, 1] and np.array_equal(n, w)


def test_default_conditional_score_when_history_missing():
    a = np.array([2.0, 1.0, -1e8])
    b = np.array([3.0, -1e8, 1.0])
    n = np.array([20.0, 0.0, 8.0])
    assert rg.adjust(a, b, n, 20).tolist() == [2.5, 1.0, -1e8]
    assert rg.adjust(a, b, n, 0).tolist() == [3.0, 1.0, -1e8]


def test_branch_conditions_and_one_day_lag_are_separate():
    values = np.ones((2, 3), int)
    phases = np.array([False, True, False])
    schedule = rg.branches(
        3 * values, values, 2 * values, phases, np.r_[True, phases[:-1]]
    )
    assert schedule[2, 0].tolist() == [2, 3, 2]
    assert schedule[3, 1].tolist() == [1, 2, 1]
    assert schedule[5, 1].tolist() == [2, -1, 2]


def test_width_pool_requires_support_from_distinct_lists():
    base = np.array([[3, 4], [1, 2]])
    observed = np.array([base, [[1, 3], [3, 4]], [[2, 3], [5, 1]]])
    assert wp.votes(base, observed, 2).tolist() == [[3, 4], [1, -1]]
    assert wp.pool(np.array([[1, 2], [2, 5], [0, 3]]), 3, "中位数").tolist() == [1, 3]


def test_extension_keeps_earlier_ranking_and_checks_seam():
    old = np.array([[3, 0, 7], [9, 1, 2]])
    actual = ext.extend_schedule(old, [False, True, True, False], [7, 2], [9, 4], 2)
    assert actual.tolist() == [[3, 0, 7, 9], [9, 1, 2, 4]]
    with pytest.raises(ValueError, match="交界"):
        ext.extend_schedule(old, [False, True, False, False], [7, 2], [9, 4], 2)


def test_activity_aggregation_all_risk_scenarios_must_be_observed():
    a = np.array(
        [[[[1.0, 1.0, 6.0], [3.0, -1e8, 6.0]]], [[[5.0, 2.0, 8.0], [6.0, 2.0, 8.0]]]]
    )
    assert ar.aggregate(a, "平均").tolist() == [[3.75, -1.0e8, 7.0]]
    assert ar.aggregate(a, "最弱风险").tolist() == [[3.0, -1.0e8, 7.0]]
    assert ar.aggregate(a, "最低").tolist() == [[1.0, -1.0e8, 6.0]]


def test_empty_or_depleted_model_account_cannot_distort_medial_score():
    nav = np.array([[1.0, 0.0, 0.0], [1.0, 1.2, 1.2], [1.0, 1.1, 1.3]])
    count = np.array([[0, 1, 1]] * 3)
    grades = gt.report((nav, count, count), 3, np.zeros(3), 2)
    assert grades[0] < -1e7
    shrunk = gt.shrinkage(grades[None, :], np.zeros(3, int), 1.0)[0]
    assert shrunk[0] < -1e7 and np.allclose(shrunk[1:], grades[1:].mean())


def test_market_trend_does_not_use_signal_day_close():
    a = np.arange(1.0, 75.0)[:, None]
    assert ob.market_state(a, [(57, 0)]) == [True]
    a[57:] = 0.0
    assert ob.market_state(a, [(57, 0)]) == [True]


def test_agreement_requires_same_theme_same_day_and_two_providers():
    base = pd.DataFrame(
        dict(t=[1, 2, 3, 4], j=[0, 0, 0, 0], bull=[True, True, True, False])
    )
    votes = pd.DataFrame(
        dict(
            t=[1, 1, 2, 2, 3, 3],
            j=[0] * 6,
            k=[1, 1, 2, 3, 4, 4],
            provider=["dc", "tdx", "dc", "tdx", "dc", "dc"],
            lag=[1] * 6,
            bullish=[True] * 6,
        )
    )
    q = pd.concat(ob.policies(base, votes))
    assert q.loc[q.algo == "ext_joint_1", "t"].tolist() == [1, 4]
    assert q.loc[q.algo == "ext_any_5", "t"].tolist() == [4]


def test_displaced_follows_old_position_but_excludes_sale_day():
    base = pd.DataFrame(
        [["2", "X", "3", "5", 0.0, False], ["5", "Y", "6", "8", 0.1, False]],
        columns=["signal", "code", "entry", "exit", "net", "bull"],
    )
    extra = pd.DataFrame([["1", "Z", "2", "5", 0.0, True]], columns=base.columns)
    changed = displaced.pairs(base, extra).set_index("code")
    assert changed.loc["X", "held"] == "Z" and changed.loc["Y", "held"] == ""


def test_committee_last_tie_and_excluded_na():
    a = np.array([np.nan, 4.0, 4.0, 1.0, -1.0])
    assert committee.eligible(a, 0).tolist() == [1, 2]
    assert committee.eligible(a, 50).tolist() == [1, 2]
    assert committee.eligible(a, 100).tolist() == [1, 2, 3, 4]
    assert not committee.eligible(np.full(3, np.nan), 10).size


def test_synthetic_vote_exactly_matches_independent_rational_tally():
    rng = np.random.default_rng(131)
    n = 12
    settings = pd.DataFrame(dict(group=np.arange(9), gate=np.arange(9) % 3))
    keys = settings.to_numpy()
    groups = np.array([[0, 2], [2, 5], [5, 9]])
    sets = [np.arange(i, j) for i, j in groups]
    order = rng.integers(-1, 8, size=(9, 2, n), dtype=np.int16)
    enabled = rng.random((3, 8, n)) >= 0.3
    picks = rng.integers(-1, 2, size=(8, n))
    shape = np.arange(8) // 2
    x, count = committee.tally(
        np.zeros(n, int), groups, np.arange(9), keys, order, enabled, picks
    )
    weights = np.array(
        [[int(i in w) for i in committee.FAMILIES] for w in committee.BLOC]
    )
    data = committee.combine(weights, np.asarray(committee.REQUIRED), count, x, shape)
    daily = data.reshape(-1, 2, n)
    for j in range(n):
        expected, _ = committee.standard(
            j, settings, order, enabled, picks, sets, shape
        )
        assert np.array_equal(daily[:, :, j], expected)


def test_committee_held_tie_is_not_replaced_by_available_lower_rank():
    names = [np.array([[0, 0], [1, 0]])]
    order = np.array([[[1], [0]], [[1], [2]]])
    enabled = np.array([[[True], [False], [True]]])
    choice, _ = vr.selection(0, names, order, enabled, "跟随多数", 10, np.arange(3))
    assert choice == [-1, 0]


def test_december_reweight_cannot_see_month_after_end():
    days = np.array(["20221129", "20221130", "20221201", "20221230", "20230103"])
    assert vr.slots_by_day(days, "每月")[1].tolist() == [0, 1, 1, 2, 2]
    assert vr.slots_by_day(days, "每年")[1].tolist() == [0, 0, 0, 2, 2]
    assert vr.slots_by_day(days[:-1], "每年")[1].tolist() == [0, 0, 0, 0]


def test_random_priority_is_the_same_across_dates_if_fixed():
    x = np.array([[1, 2, -1], [1, 2, -1], [0, -1, -1], [1, 2, -1]], np.int16)
    draw = ties.simulated(x, np.array([2018, 2019, 2019, 2019]), 3, 101, 99, "固定重排")
    assert np.array_equal(draw[:, 0], draw[:, 3]) and np.all(draw[:, 2] == 0)


def test_business_reference_excludes_every_member_in_current_wave():
    rng = np.random.default_rng(17)
    x = sp.rescale(rng.normal(size=(7, 12)))
    y = sp.rescale(rng.normal(size=(2, 12)))
    mask, n, group = sp.reference(x, np.full((7, 2), 2), np.array([True] * 6 + [False]))
    count, result, other, market = sp.anchors(
        0, 1, np.array([1, 2]), np.ones(2), mask, n, group, x, y
    )
    expected = x[3:6].sum(axis=0)
    assert count == 3 and np.isclose(result, sp.pair(x[0], expected))
    assert np.isclose(other, min(sp.pair(x[1], expected), sp.pair(x[2], expected)))
    assert np.isclose(market, sp.pair(y[1], expected))
    short = sp.anchors(0, 1, np.array([1, 2, 3]), np.ones(3), mask, n, group, x, y)
    assert short[0] == 2 and np.isnan(short[1:]).all()


def test_neutralization_has_no_dependency_on_future_or_vector_sign():
    rng = np.random.default_rng(92)
    x = sp.rescale(rng.normal(size=(12, 8)))
    y = sp.rescale(rng.normal(size=(15, 8)))
    a, b = sp.split(x, y, 2, True)
    c, d = sp.split(x, -y, 2, True)
    assert np.allclose(c, a) and np.allclose(b, -d)
    z = rng.normal(size=(145, 3))
    past = sp.windows(z, 124)
    z[124:] = 0.0
    assert np.array_equal(past, sp.windows(z, 124))

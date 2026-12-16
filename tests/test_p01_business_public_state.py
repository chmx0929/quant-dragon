"""月度切换、行情统计、价格窗口和公告时间。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    ballot_pool as bp,
    joint_grade as jg,
    lookback_grid as lk,
    public_state as ps,
    release_dates as rd,
)


def test_consecutive_months_never_change_held_position_in_uncertainty():
    vals = np.array([0.56, 0.55, 0.60, 0.8, 0.48, 0.45, 0.40, np.nan, 0.40, 0.40, 0.70])
    got = bp.confirm(vals, 0.5, 0.05, 2, hold=True)
    assert got.tolist() == [
        False,
        False,
        False,
        True,
        True,
        True,
        True,
        True,
        True,
        False,
        False,
    ]
    for i in range(1, len(vals)):
        np.testing.assert_array_equal(
            got[:i], bp.confirm(vals[:i], 0.5, 0.05, 2, hold=True)
        )
    assert not bp.confirm(np.array([0.5, 0.5, 0.5]), 0.5, 0, 1).any()
    assert bp.confirm(np.array([1.0, np.nan, 0.5]), 0.5, 0, 1).tolist() == [
        True,
        False,
        False,
    ]


def test_full_uses_selected_rank_and_breaks_ties_conservatively():
    data = np.array(
        [
            [0.4, 0.26, 0.1],
            [0.8, 0.4, 0.30],
            [0.7, 0.4, 0.25],
            [0.6, 0.1, 0.3],
            [0.5, 0.1, 0.3],
        ]
    )
    rank, full = bp.decide(data, "mean", 0.05, 2, "immediate")
    assert rank.tolist() == [False, False, True, True, True]
    assert full.tolist() == [True, True, False, True, True]
    assert bp.decide(data, "mean", 0.05, 2, "confirm")[1].tolist() == [
        False,
        True,
        True,
        True,
        True,
    ]


def test_mean_median_and_equal_vote_do_not_impute_unavailable():
    data = np.array(
        [
            [[0.4, 0.26, 0.1], [np.nan] * 3],
            [[0.7, 0.25, 0.85], [np.nan] * 3],
            [[0.5, 0.1, 0.3], [np.nan] * 3],
        ]
    )
    for name, expected in (
        ("median", [0.5, 0.25, 0.3]),
        ("mean", [1.6 / 3, 0.61 / 3, 1.25 / 3]),
        ("vote", [1 / 3, 1 / 3, 2 / 3]),
    ):
        x = bp.aggregate(data, name)
        assert np.allclose(x[0], expected) and np.isnan(x[1]).all()
    with pytest.raises(ValueError):
        bp.aggregate(data, "xx")


def test_combination_switches_keep_routes_aligned_by_day_and_strategy(monkeypatch):
    days = np.array(["20220228", "20220301", "20220331", "20220401", "20220429"])
    dates = days[[0, 2, 4]]
    monkeypatch.setattr(bp, "read", lambda p: pd.DataFrame({"update": dates}))
    menu = np.arange(4 * 3 * 5).reshape((4, 3, 5))
    keys = np.array([[[0, 0, 1], [0, 1, 1]], [[1, 0, 1], [0, 0, 1]]], bool)
    a, b = bp.apply(menu, keys, days)
    for i in range(2):
        for j in range(3):
            for t in range(5):
                k = i * 3 + j
                z = t // 2
                expected = int(keys[i, 0, z]) + 2 * int(keys[i, 1, z])
                assert a[k, t] == menu[expected, j, t]
                assert b[k, t] == keys[i, 1, z]


def test_market_prices_and_downside_are_rebuilt_from_the_eligible_board():
    days = np.array(["20230131", "20230201"])

    def m(a, b):
        return np.array([a, b], float)

    p = SimpleNamespace(
        pos=dict(zip(days, [0, 1], strict=True)),
        close=m([10.5, 9.5, 11.0, 12.0], [9.0, 10.0, 11.0, np.nan]),
        pre_close=np.full((2, 4), 10.0),
        open=m([10.2, 9.8, 10.0, 10.0], [10.2, 10.2, 10.0, np.nan]),
        ceiling=np.full((2, 4), 11.0),
        floor=np.full((2, 4), 9.0),
        amount=np.full((2, 4), 1e5),
        bounded=np.ones((2, 4), bool),
        available=m([1, 1, 1, 0], [1, 1, 1, 0]).astype(bool),
        ret=np.zeros((2, 4)),
    )
    q = ps.indicators(p, days)
    assert q.n.to_list() == [3, 3]
    assert q.large_up.tolist() == pytest.approx([2 / 3, 1 / 3])
    assert q.large_down.tolist() == pytest.approx([1 / 3, 1 / 3])
    assert q.limit_down.tolist() == pytest.approx([0, 1 / 3])
    assert q.gap_spread.tolist() == pytest.approx([0.0, 2 / 3])
    assert q.amount.tolist() == pytest.approx([1.0, 1.0])
    assert q.concentration.tolist() == pytest.approx([1 / 3, 1 / 3])
    p.close[1, :] = 1.0
    assert ps.indicators(p, days).iloc[0].equals(q.iloc[0])


def test_percentiles_use_only_preceding_480_observations(monkeypatch):
    rng = np.random.default_rng(342)
    q = pd.DataFrame(
        rng.normal(size=(800, len(ps.FIXED))), columns=list(ps.FIXED)
    ).assign(day=np.arange(800).astype(str))
    keys = (ps.BASE, ("large_up", 20, "percentile", 0.75, 1))
    monkeypatch.setattr(ps, "signals", lambda: iter(keys))
    pts = np.array([100, 479, 498, 499, 500, 730])
    _, a, _, scores = ps.curves(q, pts.astype(str))
    assert a[1, 1].tolist() == [False, False, False, True, True, True]
    vals = q.large_up.to_numpy()
    back = np.array([vals[i - 19 : i + 1].mean() for i in range(20, 500)])
    assert scores["large_up", 20, 0.75][4] == pytest.approx(np.quantile(back, 0.75))
    q.loc[501:, "large_up"] += 500
    _, b, _, _ = ps.curves(q, pts.astype(str))
    np.testing.assert_array_equal(a[:, :, :5], b[:, :, :5])


def test_unordered_and_identical_markets_preserve_all_parameter_rows():
    q = pd.DataFrame(dict(score=[50, 50, 50, 50, 50, 50], count=[80] * 6))
    info, observed = jg.markets(q)
    assert len(info) == 245 and len(observed) < len(info)
    assert info.study.iloc[0] == "base"
    assert np.all(observed[info.key.iat[0]])
    assert sum(info.study == "grid") == 210


def test_crossed_window_grid_is_distinct_and_bidirectional():
    pairs = lk.variants()
    assert pairs[0] == (10, 10)
    assert len(set(pairs)) == len(pairs) == 256
    assert set(pairs[:9]) == {(a, b) for a in (9, 10, 11) for b in (9, 10, 11)}
    assert set(pairs) == {(a, b) for a in range(5, 21) for b in range(5, 21)}


def test_release_source_has_dated_language_and_no_later_announcements():
    q = rd.timeline(
        [
            "本次限售股份上市流通日期为2024年3月7日。上市日期为2023年3月2日。",
            "本次上市流通日:2024年3月7日。限售股份上市流通日:2025年6月26日。",
        ],
        "20240302",
    )
    assert (
        len(q) == 1
        and q[0]["page"] == 1
        and q[0]["due"] == "20240307"
        and not q[0]["past"]
    )
    assert not rd.identify("证监会核准日期为", "。")
    assert rd.category("首次公开发行限售股上市公告") == "首发"
    assert rd.category("股权分置改革限售股") == "股改"
    assert rd.category("非公开发行股份限售股流通") == "再融资"
    assert rd.category("股份激励解除限售") == "股权激励"
    assert rd.category("关于限售股的公告") == "不确定"

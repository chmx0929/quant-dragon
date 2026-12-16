"""仅用小合成数据核验业务替换和撮合边界。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid import design, events, kernel, themes
from research.p01.verify_online import post_weak_reference


def test_current_comparator_reconstructs_early_exclusion():
    frame = pd.DataFrame(
        [
            dict(
                signal="20240307",
                source="peer",
                code="A",
                weak=True,
                rank=1,
                wave=9,
                first_12=False,
                flex_weak=True,
                followers_weak=False,
            ),
            dict(
                signal="20240307",
                source="peer",
                code="B",
                weak=False,
                rank=2,
                wave=7,
                first_12=True,
                flex_weak=False,
                followers_weak=False,
            ),
        ]
    )
    book = SimpleNamespace(
        link=lambda *_: dict(wave=9),
        measure=lambda *_: dict(
            weak=True, flex=dict(weak=True), followers=dict(weak=False)
        ),
    )
    valid, n = post_weak_reference(frame, book)
    assert n == 1 and valid["rank"].tolist() == [1] and valid.code.tolist() == ["B"]
    frame.loc[0, "wave"] = 7
    with pytest.raises(ValueError):
        post_weak_reference(frame, book)


def test_clean_and_single_concept_witness():
    assert {"西部大开发", "新疆振兴", "自由贸易港"} <= themes.EXCLUDE.keys()
    row = dict(
        rid=5,
        match=True,
        market=True,
        bull=True,
        flow=True,
        liquid=True,
        regular=True,
        gain=0.1,
        main_kw="",
        intro_kw="",
        leader=False,
        core=True,
        observed=False,
    )
    df = pd.DataFrame(
        [
            {**row, "match": False, "k": 11, "strength": 0.4},
            {**row, "bull": False, "k": 12, "strength": 0.3},
            {**row, "k": 15, "strength": 0.1},
            {**row, "k": 9, "strength": 0.1},
        ]
    )
    result = themes.pick(df, "replace")
    assert result.loc[5, "k"] == 9 and result.loc[5, "rising"] == 2
    assert themes.pick(df.iloc[:2], "replace").empty
    df.loc[1, "market"] = False
    assert themes.pick(df, "replace").loc[5, "k"] == 12


def test_no_cross_day_leak_in_concept_price():
    c = np.linspace(1.0, 2.0, 280)[:, None]
    a = np.ones_like(c)
    old = themes.trends(c, a, a)
    c[266:] = 0.1
    new = themes.trends(c, a, a)
    for name in old:
        assert np.array_equal(old[name][:266], new[name][:266], equal_nan=True)
    assert old["strength"][266] == new["strength"][266]
    assert old["bull"][266] == new["bull"][266]
    assert old["regular"][266] and not new["regular"][266]


def test_pending_order_and_hold_override():
    args = (
        np.array([[0, 0]], np.int32),
        np.zeros((1, 14), np.int8),
        np.zeros((1, 15), np.int64),
        np.array([True] * 6),
        np.array([10.0, 10.0, 8.0, 7.0, 6.0, 5.0])[:, None],
        np.full((6, 1), 10.0),
        np.zeros((6, 1), bool),
        np.full((6, 1), 5, np.int32),
        6,
    )
    s = np.array(design.SELL0, np.int32)
    assert events.first_exit(s, 0, *args) == (6, 6, 0)
    args[2][0, 2] = 512
    assert events.first_exit(s, 0, *args) == (2, 5, 4)
    args[2][0, 2] = 0
    args[3][:] = False
    assert events.first_exit(s, 0, *args) == (2, 5, 2)
    args[4][:] = 10.0
    assert events.first_exit(s, 0, *args) == (4, 5, 3)


def test_failed_open_no_substitute_delayed_confirmation():
    b = np.array(design.BUY0)
    p = np.array([0, 1, 2, 3, -1])
    confirm = np.full((4, 31), 950, np.int32)
    gaps = np.zeros((4, 3))
    gaps[0, 0] = 300
    lag = np.zeros(31, np.int32)
    nxt = events.next_fill(b, p, confirm, gaps, lag, 5, 0)
    assert nxt[0] == 3 and nxt[1] == 3
    lag[4] = 1
    gaps[0, 1] = 300
    nxt = events.next_fill(b, p, confirm, gaps, lag, 5, 0)
    assert nxt[0] == 7
    confirm[0, 4] = -99999
    assert events.next_fill(b, p, confirm, gaps, lag, 5, 0)[0] == 4


def test_marked_returns_use_year_end_close_and_unsold_value():
    signals = np.array([[0, 0], [3, 0]])
    marks = np.array([100.0, 120.0, 80.0, 91.0, 90.0, 95.0])[:, None]
    opens = np.array([100.0, 100.0, 110.0, 90.0, 90.0, 92.0])[:, None]
    cuts = np.array([1, 4])
    outcomes = np.array([[3], [6]], np.int16)
    ids, curve = kernel.table(
        outcomes, np.array([0, 3]), signals, marks, opens, 1.0, 6, cuts, 0
    )
    nxt = np.array([0, 1, 1, 1, -1, -1, -1])
    row = kernel.metrics(nxt, outcomes, ids, curve, 0, 0, 6, cuts)
    assert row == pytest.approx((0.95, 1 - 80 / 120, 1.2, 0.9, 1, 0, 0, 0, 1, 0))
    assert kernel.metrics(nxt, outcomes, ids, curve, 0, 0, 6, np.array([1, 4]))[4] == 1


def test_attached_price_grid_and_strategy_counts():
    assert len(design.POOLS) == 14 and len(design.SELLS) == 48
    assert len(design.LEGACY) == 31 and len(design.GATES) == 22
    assert sum(1 for _ in design.strategies()) == 112616
    assert len(set(design.sells())) == 3250
    assert design.SELL0 in set(design.sells())

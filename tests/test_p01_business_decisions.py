"""多窗确认、空仓切换、两侧执行、训练截止的边界反例。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from research.p01.business_grid.discovery import (
    decision_cross as dc,
    decision_set as ds,
    exit_grade as eg,
    factors,
    leg_engine as le,
    line_menu as lm,
    pair_thresholds as pt,
    pair_cross as pc,
    rank_train as tr,
    bank,
    tape_check as tc,
    terminal_votes,
    utility,
)


def test_previous_period_and_exclusive_average():
    a = np.array([10.0, 12.0, 14.0, 8.0, 10.0, 9.0, 10.0, 200.0])
    mean = factors.roll(a, 3)[:, 0]
    assert np.isnan(mean[:3]).all()
    assert mean[6] == 9
    assert factors.ratio(a[5], a[2]) == pytest.approx(100 * (9 / 14 - 1))
    a[6:] = -1e8
    assert np.array_equal(mean[:7], factors.roll(a, 3)[:7, 0], equal_nan=True)


def test_switch_symmetric_boundaries_and_prefix():
    advance = np.array([0.58, 0.59, 0.49, 0.4899, 0.57, 0.61, 0.48, 0.51])
    on = advance >= 0.59
    off = advance < 0.49
    seq = pt.switch(on, off)
    assert seq.tolist() == [False, True, True, False, False, True, False, False]
    for i in range(1, len(on)):
        assert np.array_equal(seq[:i], pt.switch(on[:i], off[:i]))
    assert not pt.switch(on, off, 2).any()


def test_original_five_period_vote_is_per_stock():
    q = lm.windows().loc[[673, 678]]
    assert q.low.eq(8).all() and q.high.eq(12).all()
    assert q.need.eq(3).all() and q.total.tolist() == [5, 4]
    flags = np.array(
        [8 + 16, 32 + 64, 8 + 32 + 128, 8 + 16 + 64, 8 + 16 + 64], np.int32
    )
    actual = lm.choose(
        np.arange(5, dtype=np.int32),
        np.array([0, 0, 1, 1, 1]),
        flags,
        np.array([3, 4, 5, 4, 4]),
        q["mask"].to_numpy(),
        q.need.to_numpy(),
        2,
    )
    assert actual.tolist() == [[-1, 2], [-1, 3]]


def test_open_rejection_does_not_change_choice():
    dates = np.array([0, 0, 1])
    a = np.ones((3, 1), bool)
    selected = tc.choose(
        dates,
        np.array([0, 2, 3, 3, 3]),
        a,
        a,
        a,
        np.array([[3.0], [2.0], [1.0]], np.float32),
        a,
        np.zeros((1, 6), int),
        np.ones((1, 4), bool),
        np.ones(3, bool),
    )
    z = SimpleNamespace(
        points=pd.DataFrame({"j": [1, 2, 0]}),
        days=np.arange(4),
        levels=np.array([1, 0, 0]),
        event=np.arange(3),
        sales=np.array([[2], [2], [3]], np.int16),
        opening=np.ones((4, 3)),
    )
    c0, s0 = tc.fills(z, selected, np.ones(3, bool), [0], [0])
    c1, s1 = tc.fills(z, selected, np.array([False, True, True]), [1], [0])
    c2, s2 = tc.fills(z, selected, np.ones(3, bool), [1], [0])
    assert selected.tolist() == [[0, 2, -1, -1]]
    assert c0.tolist() == c1.tolist() == c2.tolist() == [[1, 0, -1, -1]]
    assert s0.tolist() == s1.tolist() == [[-1, 3, -1, -1]]
    assert s2.tolist() == [[2, 3, -1, -1]]


def test_switch_only_changes_entry_not_exit():
    states = np.array([[True, False, True, True, False, False, True]])
    methods = pd.DataFrame([dict(algo="two", state=0, yes=0, no=1)])
    z = SimpleNamespace(switches=states, methods=methods)
    q = ds.routes(z)
    assert q.tolist() == [[0, 1, 0, 0, 1, 1, 0]]
    p = np.array([[0] * 7, [1] * 7], np.int16)
    s = np.array([[4, 4, 5, 6, 6, -1, -1], [2, 3, 4, 5, 6, -1, -1]], np.int16)
    op = np.array(
        [[10, 10], [10, 10], [30, 12], [1, 13], [8, 10], [10, 20], [10, 22]], float
    )
    value, n, w = tr.simulate(q, np.ones_like(q, bool), p, s, op, op, 0, 7)
    assert np.allclose(value, [[1, 1, 3, 0.1, 0.8, 0.8, 0.88]])
    assert n.tolist() == [[0, 0, 0, 0, 1, 1, 2]]
    assert w.tolist() == [[0, 0, 0, 0, 0, 0, 1]]


def test_full_pair_values_compression_and_zero_terminal():
    p = np.array(
        [[0, 0, 0, 0, -1, -1], [1, 1, 1, 1, -1, -1], [1, -1, 1, -1, -1, -1]], np.int16
    )
    s = np.array(
        [[3, 3, -1, -1, -1, -1], [4, 4, 4, 6, -1, -1], [4, -1, 4, -1, -1, -1]], np.int16
    )
    op = np.array([[10, 10], [9, 5], [6, 4], [0, 7], [7, 5], [6, 2]], float)
    mask = np.array([1, 0, 1, 0, 1, 0], bool)
    idx = np.array([(i, j) for i in range(3) for j in range(3)])
    starts = np.array([0, 1, 2], np.int32)
    pack, ma, mb, count = le.grid((p, s), (p, s), mask, starts, 6, (op, op), idx)
    assert count == 27 and ma[1] == ma[2] and mb[1] != mb[2]
    assert pack[0, ma[0], mb[1]]["equity"] == 0
    assert pack[0, ma[0], mb[1]]["dd"] == 1
    for stop in (3, 4, 5):
        out, *_ = le.grid((p, s), (p, s), mask, starts, stop, (op, op), idx)
        changed = op.copy()
        changed[stop:] *= 300
        after, *_ = le.grid((p, s), (p, s), mask, starts, stop, (changed, changed))
        assert np.array_equal(out, after)
    assert np.isclose(
        bank.summarize(
            (np.array([[1.0, 0.8, 1.1]]), np.array([[0, 0, 1]]), np.array([[0, 0, 1]]))
        ).dd.iat[0],
        0.2,
    )


def test_exit_neighbors_one_parameter_and_symmetric():
    full = dc.ds.rb.recipes
    assert full.GAPS == (0, 150, 300, 500, 1100)
    from research.p01.business_grid.discovery import exits

    sales = exits.grid()
    menu = pd.DataFrame(dc.PAIRS, columns=["cap", "sell"])
    menu["id"] = np.arange(len(menu))
    a, ptr, other = eg.adjacent(sales, menu)
    assert len(menu) == 2095 and dc.encode(3, 245) == 1502
    m = set(other[ptr[1502] : ptr[1503]])
    assert m == {1083, 1503, 1526, 1550, 1921}
    assert set(zip(a.side, a.alt)) == set(zip(a.alt, a.side))
    assert 1502 not in m


def test_empty_restart_and_local_training_cutoff():
    matrix = np.zeros((2, 2, 2), pc.DTYPE)
    matrix["equity"] = 2
    matrix["n"] = 15
    matrix["w"] = 9
    matrix[1, 1, 1]["n"] = 0
    matrix[1, 1, 1]["w"] = 0
    a = np.arange(2)
    p, r = eg.scorebook(matrix, a, a)
    expected = utility.scores(2, 15, 9, 0)[0]
    assert np.allclose(p, expected)
    assert r[0, 1] == pytest.approx(expected) and r[1, 1] == eg.BAD
    local = eg.local(r, np.array([0, 1, 2]), np.array([1, 0]))
    assert local[0, 0] == pytest.approx(expected)
    assert (local.ravel()[1:] == eg.BAD).all()


def test_zero_balance_does_not_win_or_reenter_vote():
    nav = np.array([[1.0, 2.0, 0.0, 0.0, 0.0, 0.0], [1.0, 0.9, 0.8, 0.9, 1.0, 0.8]])
    count = np.array([[2, 3, 5, 5, 5, 5], [2, 3, 5, 6, 7, 8]])
    stop = np.array([2, 3, 5, 6])
    widths = np.array([2, 0])
    observed = terminal_votes.reverse(nav, count, count * 0, stop, widths)
    assert np.isfinite(observed).all()
    assert observed[0, 1, 1].tolist() == [5, 0, 0, 1]
    assert observed[0, 3, 0].tolist() == [0, 0, 0, 0]
    assert observed[0, 0, 0].tolist() == [3, 0, 2, 0]
    info = observed[:, 1, 1, :].reshape((2, 1, 4))
    with terminal_votes.terminal():
        for i in (0, 1):
            vote = terminal_votes.rl.precise(info[:: 1 - 2 * i], np.array(["S"]))
            assert vote["second"] == (i == 0)
            assert vote["share"] == 1 - i
        both = terminal_votes.rl.precise(info[[0, 0]], np.array(["S"]))
        assert both["share"] == 0.5

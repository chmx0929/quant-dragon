"""收盘状态和次日成交不可交换，剩余持仓不计成交或未来卖价。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    pair_cross as pc,
    pair_clock,
    pair_select as ps,
    gate_pairs as gp,
    bank,
    rank_train as tr,
)


def demo():
    prices = np.array(
        [[10, 9], [10, 12], [10, 24], [9, 16], [12, 10], [20, 8], [15, 18], [30, 21]],
        float,
    )
    marks = prices.copy()
    marks[2, 0] = 8
    marks[5, 1] = 4
    p = np.array([[0, 0, 0, 0, -1, 0, -1, -1], [1, 1, -1, 1, 1, 1, -1, -1]], np.int16)
    s = np.array([[4, 5, 6, -1, -1, 8, -1, -1], [2, 4, -1, 5, 6, 7, -1, -1]], np.int16)
    mask = np.array([1, 0, 0, 1, 0, 1, 0, 0], bool)
    return (p, s, prices, marks), mask


def outcome(prices, mask, stop):
    ids = np.array([0, 1, -1], np.int32)
    on, off = gp.jumps(mask, ids, prices[1])
    values = pc.marks(prices, stop)
    out = np.empty((3, 3, 3), dtype=pc.DTYPE)
    pc.both(on, off, prices[1], values, np.array([0, 1, 3]), stop, out)
    return out


@pytest.mark.parametrize("stop", [4, 5, 6, 7, 8])
def test_pair_all_states_no_same_open_swap(stop):
    prices, mask = demo()
    actual = outcome(prices, mask, stop)
    for h, start in enumerate((0, 1, 3)):
        idx = np.array([0, 1, -1], np.int32)
        routes = np.stack([np.where(mask, i, j) for i in idx for j in idx])
        sim = tr.simulate(routes, np.ones_like(routes, bool), *prices, start, stop)
        expected = bank.observe(*sim, 0, stop - start)
        assert np.allclose(
            expected,
            np.column_stack([actual[h][name].ravel() for name in pc.DTYPE.names]),
        )
    assert actual[0, 2, 2]["equity"] == 1
    assert actual[0, 2, 2]["n"] == 0


def test_pair_unclosed_ignores_all_future_prices():
    p, mask = demo()
    before = outcome(p, mask, 4)
    p[2][4:] *= 7
    p[3][4:] *= 19
    after = outcome(p, mask, 4)
    assert np.array_equal(before, after)
    assert before[0, 0, 1]["n"] == 0
    assert np.isclose(before[0, 0, 1]["equity"], 0.9)
    assert np.isclose(before[0, 0, 1]["dd"], 0.2)


def test_pair_rejected_first_no_backup():
    p, mask = demo()
    p[1][0, 0] = -1
    assert p[1][1, 0] >= 0
    v = outcome(p, mask, 4)
    assert v[0, 0, 2]["equity"] == 1
    assert v[0, 0, 1]["n"] == 0
    assert v[0, 0, 1]["equity"] == 16 / 24


def test_pair_route_anchor_and_delay():
    mask = np.array([False, True, False, False, True])
    assert pc.route(mask, 14, 576).tolist() == [-1, 14, -1, -1, 14]
    assert pc.route(mask, 14, 259, 1).tolist() == [259, 259, 14, 259, 259]
    assert pc.route(mask, 576, 576).tolist() == [-1] * 5


def test_annual_boundary_is_explicit():
    z = SimpleNamespace(
        days=np.array(
            ["20171229", "20180102", "20190102", "20200102", "20210104", "20220104"]
        ),
        book=range(576),
    )
    assert pc.period(z, "past")[0].tolist() == [1, 2, 3, 4]
    assert pair_clock.aligned(z, "past")[0].tolist() == [0, 1, 2, 3]


def test_primary_pair_rejects_empty_restart():
    v = np.zeros((3, 4, 2, 2), pc.DTYPE)
    v["equity"] = 5
    v["n"] = 20
    v["w"] = 14
    v[0, 2, 1, 1]["n"] = 0
    scores = ps.estimates(ps.scores(v))
    assert scores["joint"][1, 1] < ps.CUTOFF
    assert scores["middle"][1, 1] > ps.CUTOFF
    assert scores["joint"][0, 0] == pytest.approx(scores["middle"][1, 1])


def test_anchor_group_is_two_directions_only():
    book = pd.DataFrame({"setup": np.arange(576) // 8})
    masks = ps.subsets(book)
    assert masks["one"].sum() == 576
    assert masks["cash"].sum() == 1152
    assert masks["anchor"].sum() == 2
    assert masks["anchor"][14, 259] and masks["anchor"][259, 14]
    assert not masks["other14"][14, 11]

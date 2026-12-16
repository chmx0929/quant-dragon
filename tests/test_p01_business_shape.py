"""形态表决、退出端结算修订、分期寻参和市场归因的回归测试。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    actions,
    joint_smooth as joint,
    market_split as market,
    settlement_reach as reach,
    shape_kernel as sk,
    shape_select_kernel as choice,
    shape_votes as sv,
    utility,
)


def test_vote_methods_and_tiebreak():
    raw = np.array([[2, 2, 0], [0, 9, 1], [1, 0, 0]], np.int32)
    totals = raw.sum(1)
    enabled = np.array([[1, 1, 1], [1, 0, 0], [0, 0, 0]], bool)
    out, count = sv.elect(raw, totals, enabled, np.array([0, 1, 2]), 3)
    assert out[0].tolist() == [0, 0, 1, 1]
    assert count[0].tolist() == [2, 2, 2, 2]
    assert (out[1] == 0).all()
    assert (out[2] == -1).all() and not count[2].any()
    k = sv.expand(out[None], count[None])
    assert k[:6, 0].tolist() == [0, 0, -1, -1, -1, -1]


def paths(zeros=False):
    op = np.array(
        [
            [10.0, 10.0],
            [10.0, 10.0],
            [10.0, 20.0],
            [11.0, 9.0],
            [10.0, 10.0],
            [12.0, 10.0],
            [13.0, 10.0],
            [14.0, 10.0],
        ]
    )
    mark = op.copy()
    mark[1, 0] = 15.0
    mark[2, 0] = 7.5
    t = np.array([0, 1, 3, 4, 6], np.int32)
    stocks = np.array([0, 1, 1, 0, 1], np.int32)
    if zeros:
        op[3:, 0] = 0.0
        mark[3:, 0] = 0.0
        stocks[3] = 1
    dates = np.array([[3, 3], [3, 4], [5, 7], [6, 8], [8, 8]], np.int16)
    return t, stocks, dates, op, mark


def run_paths(events, first=0, stop=8, zero=None):
    t, code, sale, op, mark = events
    order = np.arange(len(t), dtype=np.int32)
    x, s, y = sk.intervals(sale, t, code, op, mark, stop, zero)
    scores = np.zeros((1, 2), sk.DTYPE)
    sk.replay(scores, np.array([0, len(t)]), order, t, y, s, x, first, stop, 0)
    for k, v in enumerate(scores[0]):
        direct = sk.full(t, order, op, mark, code, sale, first, stop, k)
        np.testing.assert_allclose(v.tolist(), direct, atol=1e-12, rtol=1e-12)
    return scores[0]


@pytest.mark.parametrize(
    "first,stop", [(0, 2), (0, 3), (0, 5), (1, 8), (2, 8), (3, 6), (4, 8), (6, 8)]
)
def test_early_end_rebase(first, stop):
    run_paths(paths(), first, stop)


def test_held_and_close_reentry():
    q = run_paths(paths())
    assert q[0]["n"] == 2 and q[0]["w"] == 1
    assert np.isclose(q[0]["equity"], 1.1)
    assert q[0]["dd"] == 0.5
    assert run_paths(paths(), 0, 3)[0]["n"] == 0


def test_settlement_at_zero_must_be_explicit():
    ev = paths(True)
    with pytest.raises(ValueError):
        run_paths(ev)
    date = np.array([3, 8])
    with pytest.raises(ValueError):
        run_paths(ev, zero=date + 1)
    q = run_paths(ev, zero=date)
    assert (q["n"] == 1).all() and (q["dd"] == 1.0).all() and not q["equity"].any()
    ev[-1][2, 0] = 0
    with pytest.raises(ValueError):
        run_paths(ev, zero=date)


def test_swap_first_sale_and_price(monkeypatch):
    first = "20190621"
    monkeypatch.setattr(actions, "SWAPS", {"A": ("B", first, 0.75, "a", "b")})
    v = np.array([[1.0, 2.0], [1.3, 2.0], [np.nan, 3.0], [np.nan, 4.0], [np.nan, 4.0]])
    price = np.array(
        [[18.0, 25.0], [15.0, 25.0], [np.nan, 25.0], [np.nan, 20.0], [np.nan, 22.0]]
    )
    panel = SimpleNamespace(
        aopen=v * price,
        mark=v * price,
        days=["0", "1", "2", first, "4"],
        pos={first: 3},
        codes=["A", "B"],
        delisted=np.array([[0, 0], [0, 0], [1, 0], [1, 0], [1, 0]], bool),
        close=price,
        factor=v,
    )
    offer = np.ones(price.shape, bool)
    offer[3, 1] = False
    q = SimpleNamespace(begin=0, stop=5, sell=offer)
    settled = actions.settle(panel, q)
    assert settled.quotes.offers[2, 0] == 4
    assert np.isclose(settled.opening[4, 0], 22.0 * 0.75 * 1.3)
    assert np.isnan(panel.aopen[4, 0]) and q.sell[2, 0]


def test_reach_does_not_count_negative_and_short_positions():
    p = np.array([0, 0, -1, 1, 1], np.int32)
    s = np.array([2, 3, -1, -1, 9])
    assert reach.reaches(p, s, np.array([3, 10, 10])) == 1


def test_sellers_choose_nearest_in_same_family():
    df = pd.DataFrame(
        dict(
            family=["a"] * 3 + ["b"] * 3,
            hold=[1, 5, 10] * 2,
            signals=[0, 3, 1] * 2,
            trail=0,
            take=0,
            stop=0,
            protect=0,
            atr10=0,
        )
    )
    g, n, x = choice.nearest(df)
    assert n.tolist() == ["a", "b"]
    assert x[0].tolist() == [1, 2]
    assert (g[x] == g[:, None]).all()


def test_early_selector_cannot_see_later_scores():
    rng = np.random.default_rng(11)
    a = np.zeros((6, 3), dtype=sk.DTYPE)
    a["w"] = 5
    a["n"] = 8
    a["equity"] = np.exp(rng.normal(size=(6, 3)))
    a["dd"] = rng.uniform(size=(6, 3))
    b = a[::-1].copy()
    c = b.copy()
    order = np.arange(len(a)).reshape(1, -1)
    peers = choice.adjacent(3, 1, 2)
    sellers = np.array([[2, 1], [2, 0], [0, 1]])

    def evaluate(q):
        return choice.select(
            a, b, q, order, order, peers, sellers, np.array([0, 0, 0]), 1
        )

    old, score = evaluate(c)
    c["dd"] = 1.0
    c["equity"] = 0.1
    c["equity"][3, 2] = 1e6
    actual, value = evaluate(c)
    parts = [0, 1, 3, 5]
    assert np.array_equal(old[:, :, parts], actual[:, :, parts])
    assert np.array_equal(score[:, :, parts], value[:, :, parts])
    assert actual[0, 0, 2] == 11
    assert actual[0, 0, 0] == np.argmax(
        [utility.scores(v["equity"], v["n"], v["w"], v["dd"])[0] for v in a.ravel()]
    )


def test_histogram_weights_and_counts():
    a = np.array(
        [[(2, 0, 0.5, 0.5)], [(0, 0, 1.0, 0)], [(5, 4, 4.0, 0.1)], [(1, 0, 0.0, 1.0)]],
        sk.DTYPE,
    )
    best, _, counts, h = choice.overview(a, np.array([1, 2, 3, 4]), 0, 4, np.zeros(4))
    assert np.all(best == 2)
    assert counts.tolist() == [[10, 2, 4, 4, 3, 3, 3, 0, 0]]
    assert h.sum() == 4


def test_adjacent_market_no_lookahead():
    states = pd.DataFrame(
        dict(
            update=["a", "b", "c"],
            second=[False, False, True],
            full=[False, False, True],
        )
    )
    new = states.copy()
    new.loc[2, ["second", "full"]] = False
    q = market.time_states(states, new)
    assert not q[:, :, :2].any()
    assert q[:, :, 2].tolist() == [
        [True, True],
        [True, False],
        [False, True],
        [False, False],
    ]


def test_attributions_include_interaction_once():
    x = market.TESTS.astype(float)
    y = x[:, 0] * x[:, 1] + 2 * x[:, 3]
    results = market.contribution(y[:, None, None])
    np.testing.assert_allclose(results[:, 0, 0], [0.5, 0.5, 0.0, 2.0, 0.0])


def test_voting_ignores_later_sales():
    stocks = np.array([[1, 1, 2], [0, 1, 2], [1, 0, -1]], np.int16)[:, None, :]
    ids = np.arange(3)
    out = joint.vote(stocks, ids, 1, np.array([2, 1, 0]))
    assert out[:, 0, :].tolist() == [[1, 1, 2], [1, 1, 2], [-1, 1, 2]]
    sold = np.where(stocks >= 0, 7, -1).astype(np.int16)
    assert joint.sales(stocks, sold, out, ids)[0, 0, 2] == 7
    sold[0, 0, 2] = -1
    with pytest.raises(ValueError):
        joint.sales(stocks, sold, out, ids)

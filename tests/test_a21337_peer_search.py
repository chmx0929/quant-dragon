"""微型历史，不读生产计划，不依赖大行情文件。"""

import numpy as np
import pandas as pd
import pytest
from research.a21337.account import liquidation, summaries, sweep
from research.a21337.graph import graph
from research.a21337.names import name_classes
from research.a21337.panel import local_groups, peer_features
from research.a21337.replay import hit_limit, stats
from research.a21337.refine import cross_pairs
from research.a21337.select import regimes
from research.a21337.rules import EXITS, NRULE, market, rank_all


def test_history_only_pairwise_missing_and_mutual():
    rng = np.random.default_rng(999)
    x = rng.normal(size=(40, 5))
    x[:, 1] = x[:, 0] + 0.1 * x[:, 1]
    x[[1, 3, 6], 1] = np.nan
    x[30:, 2] = np.nan
    peers, weights = graph(x)
    common = np.isfinite(x[:, 1])
    assert peers[0, 0] == 1 and peers[1, 0] == 0 and (peers[2] < 0).all()
    assert weights[0, 0] == pytest.approx(
        np.corrcoef(x[common, 0], x[common, 1])[0, 1], abs=1.0e-6
    )
    assert not (peers == np.arange(5)[:, None]).any()


def test_own_spike_not_in_peers_or_label():
    peer = np.array([[[1, 2], [0, 2], [0, 1]]] * 6, dtype=np.int16)
    mem, info = local_groups(peer, np.full_like(peer, 0.6, dtype="f4"))
    assert info[5, 0, 2] == 1 and info[5, 0, 3] == 1
    features = np.full((6, 3, 36), np.nan, dtype="f4")
    features[:, :, :5] = np.array([9, -3, 1])[None, :, None]
    peer_features(features, mem, np.ones((6, 3), bool))
    assert features[0, 0, 28] == -1 and features[0, 0, 33] == 0.5
    tag = np.array([[0], [1], [1]], dtype="i2")
    name, votes = name_classes(mem, tag, np.array([1, 2]))
    assert name[0, 0] == 1 and votes[0, 0] == 2
    assert name[0, 1] == -1


def test_limit_ceiling_and_unavailable_market():
    assert hit_limit(10.00, 10.0, 0)
    assert not hit_limit(10.16, 10.01, 150)
    assert hit_limit(10.17, 10.01, 150)
    assert NRULE == 4608 and len(EXITS) == len(set(EXITS)) == 244
    row = {
        key: 0
        for key in "advance up_stop down_stop above20 e_ma20 advance_prev market_vol break20 count score".split()
    }
    with pytest.raises(AssertionError):
        market(pd.DataFrame([row]), sentiment=True)


def test_trigger_on_buy_day_pending_sale_and_end_mark():
    f = np.zeros((5, 1, 36), np.float32)
    price = np.array([10.0, 10.0, 9.0, 9.5, 10.0])[:, None]
    mark = np.array([10.0, 11.0, 8.0, 9.5, 10.0])[:, None]
    members = np.full((5, 1, 2), -1, np.int16)
    gap = np.zeros((5, 1))
    allow = np.array([0, 1, 3, 3, 4, 5], dtype="i2")[:, None]
    et, ej = np.array([0]), np.array([0])
    sale = liquidation(
        et,
        ej,
        members,
        f,
        np.ones((5, 1), bool),
        gap,
        price,
        mark,
        allow,
        np.zeros(5),
        np.array([[4, 5, 8, 0, 0]]),
    )
    assert sale[0, 0] == 3
    z = summaries(et, ej, np.zeros(1), sale, price, mark, 5)
    np.testing.assert_allclose(z[0, 0], [0.95, 1.1, 0.8, 1.0 - 8 / 11])
    cut = summaries(et, ej, np.zeros(1), sale, price, mark, 3)
    assert cut[0, 0, 0] == 0.8
    result = np.empty((1, 1, 2, 1, 4))
    sweep(
        np.array([[0, -1, -1, -1, -1]]),
        np.ones((1, 5), bool),
        np.array([0, 150]),
        et,
        np.array([0.0]),
        sale,
        z,
        0,
        5,
        result,
    )
    np.testing.assert_allclose(result[0, 0, 0, 0], [1, 0, 0, 0])
    np.testing.assert_allclose(result[0, 0, 1, 0], [0.95, 1 - 8 / 11, 1, 0])
    assert stats(
        pd.DataFrame(dict(nav=[1.0, 1.1, 0.8, 0.95], n=[0, 0, 0, 1], w=[0] * 4))
    )["dd"] == pytest.approx(1 - 8 / 11)


def test_risk_before_rank_and_tomorrow_has_no_effect():
    x = np.ones((2, 2, 36), np.float32)
    x[:, :, 0] = 4
    x[:, :, 5] = 2
    x[:, :, 8] = 8
    x[:, 0, 9] = 3
    x[:, :, 12] = 2
    eligible = np.ones((2, 2), bool)
    eligible[0, 0] = False
    result = rank_all(x, eligible)
    assert result[2903].tolist() == [1, 0]
    x[1] = np.nan
    np.testing.assert_array_equal(result[:, 0], rank_all(x, eligible)[:, 0])


def test_two_sides_share_one_position_and_lock_exit():
    # 第一天的左侧信号占仓至第 3 日开盘。期间不能切换卖法，卖出当晚可再选。
    days = np.array([0, 1, 3])
    side = np.array([True, False, False])
    sold = np.array([[3, 4], [3, 4], [5, 6]])
    book = np.ones((3, 2, 4))
    book[:, :, 3] = 0.0
    book[0, 0] = [1.5, 1.5, 1, 0]
    book[1, 1] = [8, 8, 1, 0]
    book[2, 1] = [0.8, 1, 0.8, 0.2]
    out = cross_pairs(
        np.arange(3), days, side, np.zeros(3), sold, book, np.array([150])
    )
    np.testing.assert_allclose(out[0, 1], [1.2, 0.2, 2, 1, 1])


def test_regime_boundary_is_inclusive():
    frame = pd.DataFrame(
        dict(
            advance=[0.5, 0.49],
            above20=[0.5, 0.49],
            e_ma20=[0, -1],
            market_vol=[1.1, 1.09],
            e5=[0, -1],
        )
    )
    state = regimes(frame)
    for key in ("站上20日线≥50%", "上涨占比≥50%", "大盘成交比≥1.1"):
        assert state[key].tolist() == [True, False]

"""核对观察开关、年度切换和多仓。证券仅用数字且数据手工给定。"""

from types import SimpleNamespace as Box
import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    bank,
    basket,
    confirm_menu,
    roster,
    rolling,
    rotate,
    tiered,
    truncate,
    utility,
)


def test_rank_distinct_setup_and_use_stable_coordinate_for_tied_scores():
    q = pd.DataFrame(
        dict(setup=["修复", "修复", "突破", "低吸", "动量"], template=[1, 2, 1, 4, 0])
    )
    score = [7, 8, 7, -1e8, 7]
    assert roster.lineups(q, score, "不同买点", 3) == [1, 2, 4]
    assert roster.lineups(q, score, "原序", 3) == [1, 0, 2]
    assert roster.lineups(q, score, "不同模板", 3) == [1, 0, 4]


def test_first_holdout_uses_close_immediately_before_year_boundary():
    days = np.array(
        [
            "20221130",
            "20221201",
            "20221230",
            "20230103",
            "20230331",
            "20230403",
            "20231229",
            "20240102",
        ]
    )
    assert roster.changes(days, "每年").tolist() == [2, 6]
    assert roster.changes(days, "每季").tolist() == [2, 4, 5, 6]


def test_pause_uses_only_completed_virtual_orders_before_the_signal_day():
    change = np.array([[0, 1, 0, 1, 0, 1, 0, 1, 1, 1, 1, 1, 1, 1, 1, 0]])
    gain = np.array([[0, 1, 0, 0, 0, 1, 0, 0, 1, 0, 0, 1, 1, 1, 1, 0]])
    n, w = change.cumsum(axis=1), gain.cumsum(axis=1)
    for width, need, lag in [(8, 5, 1), (4, 2, 2), (3, 2, 5)]:
        flag = roster.observer(n, w, width, need, lag)
        for day in range(change.shape[1]):
            closed = np.where(change[0, : max(0, day - lag + 1)])[0]
            assert flag[0, day] == (
                len(closed) < width or gain[0, closed[-width:]].sum() >= need
            )
    live = roster.observer(n, w, 8, 5, 1)
    assert live[0, 11] and not live[0, 12] and live[0, 15]


def test_no_substitute_at_open_and_no_repeat_security_across_sleeves():
    p = np.array([[0, -1, -1, -1], [1, -1, -1, -1], [0, -1, -1, -1]], dtype=np.int16)
    sold = np.array([[-1] * 4, [2, -1, -1, -1], [3, -1, -1, -1]], dtype=np.int16)
    keys = np.where(p >= 0, 4, -1).astype(np.int16)
    opens = np.ones((4, 2))
    opens[2, 1] = 1.4
    gates = np.ones_like(p, bool)
    order = np.tile(np.array([[0], [2], [1]], np.int16), (1, 4))

    def evaluate(method, themes):
        return tiered.book(
            order,
            gates,
            3,
            method,
            themes,
            p,
            sold,
            keys,
            opens,
            np.ones_like(opens),
            0,
            4,
        )

    v, n, plans = evaluate(0, False)
    assert plans[:, 0].tolist() == [0, 1]
    assert np.all(v[0] == 1) and v[1, -1] == pytest.approx(1.4)
    assert n[:, -1].tolist() == [1, 1]
    assert evaluate(0, True)[2][:, 0].tolist() == [0, -1]
    assert evaluate(1, False)[2][:, 0].tolist() == [0, -1]


def test_control_order_cannot_switch_exit_mid_hold_after_rerank():
    picks = np.array([[0, -1, 1, -1, -1], [1, 1, 1, 1, -1]], np.int16)
    sold = np.array([[3, -1, 4, -1, -1], [2, 3, 4, 5, -1]], np.int16)
    op = np.ones((5, 2))
    op[3, 0] = 1.25
    op[2, 1] = 2
    mark = np.ones_like(op)
    mark[1:3, 0] = [0.6, 0.9]
    route = np.array([0, 1, 1, 1, 1], np.int16)
    original = bank.shadow(route, picks, sold, op, mark, 0, 5)
    assert original[:, 2].tolist() == [0, 1, 0, 0, 1]
    assert original[:, 3].tolist() == [0, 0, 0, 1, 0]
    assert original[:, 4].tolist() == [1, 0, 0, 1, 0]
    assert original[:, 0].tolist() == pytest.approx([1, 0.6, 0.9, 1.25, 1.25])
    assert original[-1, 5] == 1


def test_end_of_year_open_position_is_marked_and_future_value_unavailable():
    p = np.array([[0, -1, -1, -1]], np.int16)
    sold = np.array([[3, -1, -1, -1]], np.int16)
    opening = np.array([[1.0], [1.0], [1.0], [8.0]])
    mark = np.array([[1.0], [0.7], [1.1], [8.0]])
    container = bank.Set(
        Box(p=Box(days=list("abcd")), begin=0, stop=4),
        pd.DataFrame(),
        None,
        p,
        sold,
        np.zeros((1, 4, 4)),
        opening,
        mark,
        pd.DataFrame(index=np.arange(4)),
        "all",
    )
    early = truncate.truncate(container, 3)
    assert early.sold[0, 0] == 3 and early.mark.max() == pytest.approx(1.1)
    bundle = bank.evaluate(early, np.zeros((1, 3), np.int32))
    n, w, equity, draw = bank.observe(*bundle, 0, 3)[0]
    assert n == w == 0 and equity == pytest.approx(1.1) and draw == pytest.approx(0.3)
    assert early.curves[0, 0].tolist() == pytest.approx([1.1, 0.7, 1.1, 0.3])


def test_risk_adjustment_keeps_original_day_and_stock_cells():
    q = pd.DataFrame(dict(row=[0, 0, 1, 1], clear=[1, 0, 1, 1]))
    order = np.arange(4)
    allowed = np.array([True, True, True, True])
    preference = np.array([0.0, 5.0, 0.0, 5.0])
    chosen = rotate.choose_links(q, order, allowed, preference, 3)
    assert chosen.tolist() == [0, 3, -1]
    assert rotate.choose_links(q, order, allowed, preference, 3, False).tolist() == [
        1,
        3,
        -1,
    ]


def test_scoring_does_not_require_dominance_in_every_dimension():
    def score(eq, n, w, dd):
        return utility.scores(eq, n, w, dd)[0]

    assert score(4.867, 52, 40, 0.0922) > score(5.285, 43, 30, 0.184)
    v = np.array([0.98, 0.72, 0.91, 1.12])
    stats = rolling.stats(v, np.array([0, 0, 1, 1]), np.array([0, 0, 1, 1]), 0, 4)
    assert stats == pytest.approx((1, 1, 1.12, 0.28))


def test_alternative_membership_changes_stock_ranking_before_the_open():
    days = np.array([0, 0, 1, 1])
    ids = np.array([1, 2, 1, 2])
    mode = np.ones((4, 1), bool)
    criteria = np.ones((4, 1), bool)
    terms = np.array([[0, 0, 0, 0, 0, 0]])
    market = np.array([[True, False]])
    price = np.array([[5.0], [5.0], [3.0], [7.0]], np.float32)

    def signal():
        return confirm_menu.choose(
            days, ids, criteria, criteria, criteria, price, market, mode, terms
        )

    assert signal().tolist() == [[1, -1]]
    mode[0, 0] = False
    assert signal().tolist() == [[2, -1]]


def test_slots_decide_does_not_double_book_same_concept_or_occupied_slot():
    priority = np.array([0, 1, 2])
    held = np.array([2, -1])
    topic = np.array([10, -1])
    offers = np.array([2, 3, 4])
    classes = np.array([10, 10, 11])
    chosen, _ = basket.decide(
        priority,
        True,
        basket.MANY,
        priority,
        held,
        topic,
        np.ones(2, bool),
        offers,
        classes,
        0,
    )
    assert chosen.tolist() == [-1, 2]

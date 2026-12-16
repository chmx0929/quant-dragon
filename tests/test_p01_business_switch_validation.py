"""切换时点、观察账户、跨期和对照抽样的最小行为合约。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from research.p01.business_grid.discovery import (
    continuation as extension,
    continuity as ct,
    guard_transfer as gt,
    matched_shuffle,
    month_shuffle as shuffle,
    monthly_uncertainty as confidence,
    nested,
    omissions,
)


def test_monthly_bonus_favors_prior_pair_but_does_not_skip_floor():
    grades = np.array([[[2.0, 1.8, 1.6]], [[1.4, 1.8, 2.0]], [[1.2, 1.1, 1.0]]])
    shapes = np.array([0, 1, 0])
    chosen = ct.choose(grades, shapes, 0, 1.2, 0.25, False)
    assert chosen.tolist() == [[0, 1, 0], [1, 2, -1]]
    assert ct.choose(grades[:2], shapes, 0, 1.2, 0.25, True).tolist() == [
        [0, 2],
        [1, 1],
    ]
    assert ct.choose(grades[:2], shapes, 0, 1.2, 0.0, False)[:, 1].tolist() == [2, 1]


def test_monthly_changing_the_winners_never_changes_a_sale_or_buys_twice():
    order = np.array([[0, 1, 1, 1, 1], [1, 0, 0, 0, 0]], dtype=np.int16)
    # 同一天两条规则都提议 0，仅首仓能下单。第二天持仓中，第二仓也不能接同一代码。
    picks = np.array([[0, 0, 0, -1, -1], [0, 0, 1, -1, -1]], np.int16)
    sold = np.array([[3, 3, 4, -1, -1], [2, 3, 4, -1, -1]], np.int16)
    px = np.array([[8.0, 9.0], [10.0, 9.0], [8.0, 10.0], [13.0, 11.0], [20.0, 11.0]])
    wealth, n, w = ct.two(
        order, np.ones_like(picks, dtype=bool), picks, sold, px, px, 0, 5, False
    )
    assert np.allclose(wealth[0], [1.0, 1.0, 0.8, 1.3, 1.3])
    assert np.allclose(wealth[1], 1)
    assert n.tolist() == w.tolist() == [0, 0, 0, 1, 1]


def test_rejected_open_does_not_give_the_same_signal_to_a_different_slot():
    schedule = np.array([[0, 0, -1], [1, 1, -1]], np.int16)
    picks = np.array([[0, -1, -1], [0, -1, -1]], np.int16)
    sold = np.array([[-1, -1, -1], [2, -1, -1]], np.int16)
    px = np.array([[10.0], [10.0], [19.0]])
    wealth, n, w = ct.two(
        schedule, np.ones_like(picks, dtype=bool), picks, sold, px, px, 0, 3, False
    )
    assert np.all(wealth == 1) and not n.any() and not w.any()


def test_missing_order_applies_to_any_slot_of_that_code_and_signal_only():
    order = np.array([[1, 0, 1], [0, 1, 0]])
    picks = np.array([[2, 3, 2], [2, 4, 3]])
    x = omissions.void(order, picks, np.array([[0, 2], [1, 4], [-1, -1]]))
    assert x.tolist() == [[-1, 0, 1], [-1, -1, 0]] and order[0, 0] == 1


def test_block_randomization_keeps_day_industry_known_risks_and_return_bin():
    q = pd.DataFrame(
        dict(
            t=[11, 11, 11, 11, 11, 11, 12, 11],
            j=np.arange(8),
            r1=[1.0, 1.0, 3.0, 1.0, 1.0, 1.0, 1.0, 1.0],
            r5=[0, 0, 0, 0, 7, 0, 0, 0],
            k=range(10, 18),
            same_up=range(8),
            same_ret=range(20, 28),
        )
    )
    v = SimpleNamespace(stages=np.array([1, 1, 1, 1, 1, 2, 1, 1]))
    order, bounds = matched_shuffle.groups(
        q, v, "joint", np.array([2, 2, 2, -1, 2, 2, 2, -1])
    )
    assert len(bounds) == 8
    nontrivial = False
    for seed in range(20):
        idx = shuffle.permute(len(q), order, bounds, seed)
        assert set(idx[:2]) == {0, 1} and np.array_equal(idx[2:], np.arange(2, 8))
        a = shuffle.assigned(q, idx, 1)
        b = shuffle.assigned(q, idx, 2)
        assert np.array_equal(a.k, q.k.to_numpy()[idx]) and a.same_ret.equals(
            q.same_ret
        )
        assert b.k.equals(q.k) and np.array_equal(b.same_up, q.same_up.to_numpy()[idx])
        nontrivial |= idx[0] == 1
    assert nontrivial


def test_shuffle_changes_concept_exit_but_never_the_known_opening_exclusion():
    ids = np.full((3, 4, 5), -1, np.int16)
    ids[:, 3, 0] = 0
    row = np.array([0, 1])
    sale = np.full((2, 8), 5, np.int16)
    allowed = np.full((2, 8), 5, np.uint8)
    offers = np.broadcast_to(np.arange(6)[:, None], (6, 2))
    fade = np.zeros((5, 2), bool)
    fade[1, 1] = True
    args = (ids, row, row, sale, allowed, offers, fade, np.array([1, 0]))
    picks, a = shuffle.execute(*args, 1)
    assert a[:, 3, 0].tolist() == [2, -1, 2] and picks[:, 3, 0].tolist() == [0, 0, 0]
    assert shuffle.execute(*args, 2)[1][:, 3, 0].tolist() == [5, -1, 5]


def test_paired_increments_recover_equity_and_treat_ties_as_no_win():
    wealth = np.array([[1.0, 1.15, 1.03], [1.0, 1.15, 1.03]])
    n = np.array([[0, 1, 2], [0, 1, 2]])
    w = np.array([[0, 1, 1], [0, 1, 1]])
    sample = (wealth, n, w)
    path = confidence.returns(sample)
    assert np.allclose(path[:, :, 0].cumprod(axis=1), wealth)
    assert path[0, :, 2].tolist() == [0, 1, 0]
    assert confidence.fingerprint(sample, 0) == confidence.fingerprint(sample, 1)
    n[0, 0] = 1
    assert confidence.fingerprint(sample, 0) != confidence.fingerprint(sample, 1)


def test_extension_cannot_disguise_changed_history_as_a_new_exit(monkeypatch):
    day = extension.fs.LAST
    h = pd.DataFrame(dict(day=[day, "20261207"], nav=[1.0, 1.2]))
    old = pd.DataFrame(
        [
            dict(
                signal="20261201",
                entry="20261202",
                exit_signal="",
                exit="",
                code="a",
                reason="",
            )
        ]
    )
    later = old.assign(exit_signal="20261207", exit="20261208", reason="触发")
    monkeypatch.setattr(extension, "history", lambda *_: (h.iloc[:1], old))
    extension.verify_prefix(h, later, "online", 2022)
    with pytest.raises(ValueError, match="交界交易记录"):
        extension.verify_prefix(h, later.assign(code="b"), "online", 2022)
    with pytest.raises(ValueError, match="旧净值不同"):
        extension.verify_prefix(h.assign(nav=[1.1, 1.2]), later, "online", 2022)


def test_prefix_metrics_cannot_use_the_next_price_or_future_win():
    nav = np.array([np.linspace(1.0, 1.4, 961), np.ones(961)])
    n = np.zeros_like(nav, dtype=np.int16)
    w = n.copy()
    n[0, 910:] = w[0, 910:] = 1
    first = nested.metrics((nav, n, w), 960)
    nav[:, -1] = [0.02, 8.0]
    n[1, -1] = w[1, -1] = 4
    assert np.isnan(first[1]).all()
    assert np.allclose(first, nested.direct((nav, n, w), 960), equal_nan=True)


def test_neighborhood_is_equal_weighted_per_axis_and_never_crosses_family():
    fields = dict(
        window=480, basis="等权", gate=4, threshold="不限", margin=0.0, retain=False
    )
    q = pd.DataFrame(
        [
            dict(kind=k, cycle=m, shrink=s, keep=True, **fields)
            for k in ("S", "C")
            for m in ("每月", "每年")
            for s in (0.0, 0.5)
        ]
    )
    values = np.array([1.0, 3.0, 5.0, 9.0, 200.0, 300.0, 400.0, 500.0])[:, None].repeat(
        4, axis=1
    )
    scores = nested.local(values, nested.dimensions(q))
    assert scores[0, 0] == 2.5
    rank = nested.winners(values, scores, nested.selectors(q))
    assert rank[rank.source == "S"].row.eq(3).all()
    assert rank[rank.source == "合并"].row.eq(7).all()


def test_inactive_expert_is_not_replaced_by_second_in_list():
    settings = pd.DataFrame(dict(group=[0], gate=[1]))
    order = np.array([[[0, 0, 0, 0], [1, 1, 1, 1]]], np.int16)
    flags = np.ones((2, 2, 4), bool)
    flags[1, 0, 1] = False
    result = nested.assign(np.array([[-1, 0, 0, 0]]), settings, order, flags)
    assert result[0].tolist() == [[-1, -1, 0, 0], [-1, 1, 1, 1]]


def test_models_must_have_a_full_window_of_real_observations_before_admission():
    nav = np.ones((2, 540))
    nav[:, 450:] = 1.2
    n = np.zeros((2, 540), np.int16)
    n[:, 450:] = 1
    assert gt.report((nav, n, n), 519, np.array([0, 40]), 480)[1] < -1.0e7
    scores = gt.report((nav, n, n), 520, np.array([0, 40]), 480)
    assert scores[0] == scores[1] > 0
    raw = np.array([[-1.0e8, 10.0, 4.0]])
    assert gt.shrinkage(raw, np.zeros(3), 0.5).tolist() == [[-1.0e8, 8.5, 5.5]]


def test_tech_fallback_only_when_other_seat_has_no_valid_model():
    scores = np.array([[1.0, 0.9, -1.0e8], [0.0, 1.0, 3.0], [1.1, 0.9, 0.4]])
    permissions = np.array([[[True, True, False], [False, False, True]]])
    labels = np.array([[0, 1, 2]])
    chosen = gt.settle(
        scores,
        np.array([True, False, True]),
        permissions,
        labels,
        np.array([0.0]),
        np.array([True]),
    )
    assert chosen[0].tolist() == [[0, 0, 0], [1, 1, 2]]

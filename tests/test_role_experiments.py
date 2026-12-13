"""P01 联动研究在没有真实行情缓存的环境也能验证边界。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from research.p01.roles import execution, reconstruct, resilience, substitution
from research.p01.roles import (
    explain,
    labels,
    linkage,
    opportunity,
    selection_risk,
    summary,
)
from research.concept_roles.rotation.common import COST


def test_minute_order_respects_original_and_actual_prices():
    shape = (1, 7)
    m = SimpleNamespace(
        factor=np.full(shape, 2.0),
        pre_close=np.full(shape, 10.0),
        bounded=np.ones(shape, bool),
        ceiling=np.full(shape, 11.0),
        floor=np.full(shape, 9.0),
    )
    q = np.zeros((*shape, 5))
    q[:, :, 0] = 20.0
    q[0, 3, 0] = 0.0
    q[0, 1, 4] = 300
    q[0, 3:5, 4] = -1000
    q[0, 6, 4] = 99999
    raw = np.array([[10.29, 10.01, 10.30, 9.01, 9.0, np.nan, 11.0]])
    out = execution.opened(m, q, raw)
    assert out[0, :, 4].tolist() == [290, 300, 300, -990, -1000, 99999, 99999]
    assert out[0, :, 0].tolist() == pytest.approx(
        [20.58, 20.02, 20.60, 0.0, 0.0, 0.0, 22.0]
    )
    assert q[0, 5, 0] == 20.0
    assert q[0, 6, 4] == 99999


def test_minute_missing_volume_and_later_bars_not_used_for_entry(monkeypatch):
    data = pd.DataFrame(
        dict(
            trade_time=pd.to_datetime(
                [
                    "2022-01-04 09:31",
                    "2022-01-04 09:32",
                    "2022-01-04 09:33",
                    "2022-01-04 15:00",
                ]
            ),
            ts_code=["A"] * 4,
            open=[10.0, 11.0, 12.0, 13.0],
            close=[11.0, 12.0, 14.0, 15.0],
            vol=[1.0, 0.0, 1.0, 1.0],
        )
    )
    monkeypatch.setattr(execution.minute_io, "load_bars", lambda *a, **k: data)
    q = execution.extract("A", ["20220104"])
    assert q[0, 1] == 10.0
    assert np.isnan(q[0, 2]) and np.isnan(q[0, 3])
    assert q[0, -1] == 15.0
    data.loc[2:, "open"] = 20.0
    np.testing.assert_equal(execution.extract("A", ["20220104"]), q)


def test_group_rebuild_does_not_backfill_future_losses_or_prior_eligibility(
    monkeypatch,
):
    p = SimpleNamespace(
        days=np.arange(275),
        available=np.ones((275, 7), bool),
        amount=np.full((275, 7), 100.0),
        ret=np.full((275, 7), 0.003),
        codes=np.arange(7),
        adj=np.full((275, 7), 10.0),
    )
    p.ret[260, 0] = -0.10
    cols = np.arange(7, dtype=np.int32)[None, :]
    r = SimpleNamespace(cols=cols, times=np.array([250]), invalid=np.full((275, 7), -1))
    x = SimpleNamespace(
        p=p,
        ids=np.array([[260, 0]]),
        reg=r,
        asset=SimpleNamespace(
            masks=np.zeros((275, 7), np.int16), suppress=np.zeros((275, 7), bool)
        ),
        obs=SimpleNamespace(rel=np.array([[0, 3, 10]])),
        dates={},
    )
    monkeypatch.setattr(reconstruct, "market_bull", lambda p: np.full(275, True))
    first = reconstruct.classification(x)
    assert first.current.iloc[0] == pytest.approx(0.003)
    assert first.coverage.iloc[0] == 6 and first.low.iloc[0] == "10"
    assert first.prior.iloc[0] == pytest.approx(1.003**5 - 1)
    p.ret[261:, 1:] = -0.10
    r.invalid[262:, 3] = 262
    pd.testing.assert_frame_equal(
        first, reconstruct.classification(x), check_exact=True
    )
    r.invalid[260:, 4] = 256
    assert reconstruct.classification(x).coverage.iloc[0] == 5


def test_strong_gate_uses_actual_rank_after_skips():
    p = SimpleNamespace(days=["d0", "d1"])
    x = SimpleNamespace(
        p=p,
        ids=np.array([[0, 0], [0, 1], [0, 2]]),
        pct=np.array([7.0, 6.0, 6.2]),
        current=np.array([0.00999, 0.01, 0.015]),
    )
    assert substitution.choices(x, "linked") == [[(1, 1), (2, 2)], []]
    assert substitution.choices(x, "strict") == [[(2, 2)], []]


def test_lost_sessions_keep_pending_exit_and_occupied_slot():
    ids = np.array([[0, 0], [1, 1], [2, 2]], np.int32)
    book = np.array([[0], [1], [2], [-1], [-1], [-1]], np.int32)
    bars = np.zeros((6, 3, 5))
    bars[:, :, :4] = 10.0
    bars[3, 0, 0] = 12.0
    cue = np.array([1, 2, 3], np.int32)
    buy = np.zeros(len(book), bool)
    sell = buy.copy()
    sell[2] = True
    result = resilience.simulate(book, ids, bars, cue, 1, 300, 0, len(book), buy, sell)
    assert result[0] == pytest.approx(1.2 * (1 - COST) - 1)
    assert result[2:5] == (1, 1, 1.0)
    assert result[-1] == 1
    # 第一个信号若未成交，第二个收盘仍可安排新单。
    buy[1] = True
    assert resilience.simulate(book, ids, bars, cue, 1, 300, 0, len(book), buy, sell)[
        0
    ] == pytest.approx(-COST)


def test_evidence_members_exclude_self_prior_ineligibility_and_missing_limits():
    shape = (5, 6)
    p = SimpleNamespace(
        available=np.ones(shape, bool),
        bounded=np.ones(shape, bool),
        suitable=np.ones(shape, bool),
        close=np.full(shape, 10.0),
        factor=np.ones(shape),
        mark=np.full(shape, 10.0),
        ceiling=np.full(shape, 11.0),
        codes=["a", "b", "c", "d", "e", "f"],
    )
    r = SimpleNamespace(times=[1], cols=[range(6)], mask=[[15, 12, 12, 1, 4, 1]])
    p.close[3] = [30, 4.95, 9.9, 11.0, 8.0, 11.0]
    p.factor[3, 1] = 2.0
    p.suitable[2, 4] = False
    p.bounded[3, 5] = False
    audit = explain.events(p, r, 3, 0, 0)
    assert audit["group_n"] == 3 and audit["group_names"] == "b c d"
    assert audit["leader_n"] == 1 and audit["sealed"] == 1
    assert audit["flex_n"] == audit["followers_n"] == 2
    assert audit["flex_average"] == pytest.approx(-1)
    assert audit["flex_weak"] and audit["followers_weak"]
    assert not explain.segment([("b", 12, -0.06, False)], 4)["weak"]
    p.close[4, 1] = 0.0
    assert audit == explain.events(p, r, 3, 0, 0)
    with pytest.raises(ValueError, match="未来"):
        explain.members(p, r, 0, 0, 0)
    assert explain.members(p, r, 0, -1, 0) == []


def test_multiwave_voting_drops_half_overlap_and_current_day():
    x = SimpleNamespace(
        p=SimpleNamespace(codes=range(9)),
        ids=np.array([[8, 0]]),
        reg=SimpleNamespace(
            times=np.array([1, 2, 3, 8]),
            cols=np.array([[0, 5, 6, 7], [0, 1, 2, 4], [0, 1, 2, 3], [0, 4, 5, 8]]),
            mask=np.array([[0, 0, 1, 1], [4, 0, 1, 2], [1, 0, 2, 4], [15, 0, 1, 1]]),
            invalid=np.full((9, 9), -1),
        ),
        obs=SimpleNamespace(rel=np.array([[2, 1, 5]])),
    )
    assert linkage.alternate(x).tolist() == [[[2, 1, 5], [0, 0, 7], [-1, -1, -1]]]
    x.reg.invalid[8, 0] = 2
    assert linkage.alternate(x)[0, 1, 0] == -1


def test_multiple_comparison_centered_calendar_draws_and_paired_controls():
    w = selection_risk.weights(7, 3, 23)
    assert w.shape == (23, 7) and np.all(w.sum(axis=1) == 0)
    assert np.array_equal(w, selection_risk.weights(7, 3, 23))
    assert not selection_risk.weights(7, 7, 4).any()
    for bad in (0, 8):
        with pytest.raises(ValueError):
            selection_risk.weights(7, bad, 1)
    raw = np.random.default_rng(17).normal(0, 0.03, (4, 7))
    base = np.linspace(0.01, 0.03, 7)
    data = pd.DataFrame(dict(pool=[3, 3, 4, 4], buy=[7, 7, 7, 7], sell=[19, 0, 0, 1]))
    ctrl = selection_risk.references(data, ["pool", "buy"])
    assert ctrl.tolist() == [1, 1, 2, 2]
    with pytest.raises(ValueError, match="缺少"):
        selection_risk.references(data.drop(index=2), ["pool", "buy"])
    pooled, part = {}, {}
    selection_risk.accumulate([pooled, part], w, base, raw, ctrl, list("abcd"), bins=5)
    for key, ref in [("P01", base), ("same_buy", raw[ctrl])]:
        diff = raw - ref
        centered = diff - diff.mean(axis=1, keepdims=True)
        explicit = [
            max(sum((n[i] + 1) * row[i] for i in range(7)) for row in centered)
            for n in w
        ]
        np.testing.assert_allclose(pooled[key], explicit, atol=1.0e-12)
        assert pooled[key + "_peak"] == pytest.approx(diff.sum(axis=1).max())
    selection_risk.accumulate([pooled], w, base, raw, ctrl, list("abcd"), bins=2)
    assert pooled["P01_count"] == 8 and part["P01_count"] == 4
    np.testing.assert_allclose(pooled["P01"], part["P01"])


def test_opportunity_does_not_promote_second_choice_when_top_fails():
    bars = np.zeros((2, 4, 5))
    bars[1, 1, 4] = 300
    x = SimpleNamespace(
        ids=np.array([[0, j] for j in range(4)]),
        pct=np.array([5.5, 9.5, 6, 9.51]),
        items=(bars,),
        p=SimpleNamespace(codes=["a", "b", "c", "d"], days=["20220104", "20220105"]),
        obs=SimpleNamespace(
            rel=np.zeros((4, 3)),
            flags=np.zeros((4, 1), np.int64),
            flow=np.zeros((4, 1, 14)),
        ),
    )
    row = opportunity.candidates(x, "limit")
    assert row.code.tolist() == ["b", "c"]
    assert row["rank"].tolist() == [1, 2] and row.bought.tolist() == [False, True]
    assert opportunity.candidates(x, "p01").code.tolist() == ["b", "d"]


def test_opportunity_settlement_handles_corporate_action_suspension_and_delisting():
    p = SimpleNamespace(
        days=range(5),
        open=np.array([10.0, 10.0, 4.0, 5.0, 6.0])[:, None],
        factor=np.array([1.0, 1.0, 2.0, 2.0, 2.0])[:, None],
        sell=np.ones((5, 1), bool),
        delisted=np.zeros((5, 1), bool),
    )
    p.sell[2] = False
    day, r = opportunity.settle(p, 0, 0, 1)
    assert day == 3 and r == pytest.approx(-100 * COST)
    assert opportunity.settle(p, 0, 0, 4)[0] == -1
    p.delisted[2] = True
    assert opportunity.settle(p, 0, 0, 4) == (2, -100)
    with pytest.raises(ValueError):
        opportunity.settle(p, 0, 0, 0)


def test_no_empty_trade_win_rate_or_reset_calendar_mismatch():
    frame = pd.DataFrame(
        [
            dict(
                slice=k,
                sessions=47 if "47" in k or k == "reset-short" else 50,
                start=20220104,
                end=20261204,
                cost=100 * (COST + 0.003 * (k == "double")),
                closed=0,
                wins=0,
                win=np.nan,
                dd=0,
                total=0,
            )
            for k in summary.PERIODS
        ]
    )
    summary.validate_windows(frame)
    frame.loc[0, "win"] = 0
    with pytest.raises(ValueError, match="胜率"):
        summary.validate_windows(frame)
    frame.win = np.nan
    frame.loc[frame.slice == "reset-review", "start"] = 20260101
    with pytest.raises(ValueError, match="窗口"):
        summary.validate_windows(frame)
    with pytest.raises(ValueError, match="重名"):
        labels.rename(("one", "two"), {1: "one"})
    with pytest.raises(ValueError, match="编号"):
        labels.rename(("a", "b"), {2: "x"})
    assert "跟随弱替代" in labels.describe((0, 25, 19))


def test_extra_filters_match_original_buy_flags_for_original_breakouts():
    from research.p01.roles import conditioned, policy

    flags = np.random.default_rng(207).integers(0, 1 << 32, size=200, dtype=np.int64)
    for b in conditioned.GATES:
        for f in flags:
            for risk in (True, False):
                assert conditioned.admit(b, 9.5, f, risk, 5.5) == policy.initial_buy(
                    b, 9.5, f, risk
                )
        assert not conditioned.admit(b, 5.5, 0, False, 5.5)
        assert not conditioned.admit(b, 9.51, 0, False, 5.5)
    assert not conditioned.admit(13, 6.0, 0, False, 5.5)
    assert conditioned.admit(13, 6.0, policy.SEAL, False, 5.5)
    assert conditioned.admit(13, 6.01, 0, False, 5.5)
    assert not conditioned.admit(4, 6.1, policy.WEAK, False, 5.5)


def test_extra_priority_sorts_only_eligible_rows_and_keeps_original_ties(monkeypatch):
    from research.p01.roles import condition_report, condition_direct, policy

    x = SimpleNamespace(
        p=SimpleNamespace(days=["a", "b", "c"]),
        ids=np.array([[0, 0], [0, 1], [0, 2], [0, 3], [0, 4], [1, 1], [1, 0]]),
        pct=np.array([6.0, 7.0, 9.5, 5.6, 5.5, 8.0, 5.8]),
    )
    f = np.array(
        [
            0,
            policy.WEAK | policy.CONFIRMED,
            policy.CONFIRMED,
            policy.CONFIRMED,
            0,
            policy.WEAK,
            0,
        ]
    )
    actual = condition_report.ordering(x, 12, 4, f)
    assert actual == [[(2, 2), (3, 3), (0, 0)], [(6, 0)], []]
    alone = condition_report.ordering(x, 0, 4, f)
    assert alone == [[(0, 0), (2, 2), (3, 3)], [(6, 0)], []]
    rows = [
        dict(day=x.p.days[d], code=j, flag=f[i])
        for i, (d, j) in enumerate(x.ids)
        if x.pct[i] > 5.5
    ]
    monkeypatch.setattr(
        condition_direct,
        "check_signal",
        lambda _, r: (
            bool(r["flag"] & policy.CONFIRMED),
            bool(r["flag"] & policy.WEAK),
        ),
    )
    assert condition_direct.tier(None, rows) == {"a": {2, 3}, "b": {0}}


def test_extra_comparison_requires_improved_win_and_net_in_each_library():
    from research.p01.roles import conditioned

    rows = pd.DataFrame(
        dict(
            pool=[0, 12, 12, 12, 12],
            gate=[0, 0, 1, 2, 3],
            sell=[19] * 5,
            full_closed=[100, 80, 50, 82, 70],
            full_win=[0.5, 0.51, 0.53, 0.54, 0.52],
            full_total=[3, 5, 4, 6, 7],
            full_dd=[0.2, 0.2, 0.19, 0.15, 0.1],
            screen_total=[0.2, 0.2, 0.4, 0.15, 0.25],
            review_total=[0.3, 0.3, 0.3, 0.3, 0.35],
        )
    )
    other = rows.copy()
    other.loc[1, "full_win"] = 0.50
    result = conditioned.compare({"peer": rows, "theme": other})
    assert result.both.tolist() == [False, False, True, True, True]
    assert result.also_size.tolist() == [False, False, False, True, True]
    assert result.also_recent.tolist() == [False, False, False, False, True]


def test_first_valid_signal_is_frozen_even_if_the_open_fails():
    from research.p01.roles import attribution as mod

    q = pd.DataFrame(
        {
            "t": [0, 0, 0, 1, 1, 2],
            "rank": [1, 2, 3, 1, 2, 1],
            "idx": [7, 8, 9, 10, 11, 12],
            "weak": [False, False, False, True, False, True],
            "strong": [False, True, True, True, False, False],
            "bought": [False, False, True, True, False, True],
        }
    )
    assert mod.arrange(q, 0, 4).idx.tolist() == [7, 11]
    assert mod.arrange(q, 12, 4).idx.tolist() == [8, 11]
    assert mod.arrange(q, 0, 0).idx.tolist() == [7, 10, 12]
    toggled = q.assign(bought=~q.bought)
    assert mod.arrange(toggled, 12, 4).idx.tolist() == [8, 11]


def test_placebo_preserves_observable_counts_and_unchanged_strata():
    from research.p01.roles import attribution as m

    q = pd.DataFrame(
        {
            "signal": ["20220104", "20220104", "20220105", "20220105", "20230612"],
            "t": [0, 0, 1, 1, 3],
            "rank": [1, 2, 1, 2, 1],
            "weak": [True, False, False, False, False],
            "seen": [True, False, True, True, True],
            "strong": [True, True, True, False, False],
            "group_n": [4, 3, 4, 6, 1],
        }
    )
    a, b = (
        m.permutations(q, key, 100, np.random.default_rng(6))
        for key in ["weak", "strong"]
    )
    assert np.array_equal(a[0], q.weak)
    assert np.array_equal(b[0], q.strong)
    assert (a[:, [0, 2]].sum(axis=1) == 1).all() and a[:, 2].any()
    assert not a[:, [1, 3, 4]].any()
    assert (b[:, [2, 3]].sum(axis=1) == 1).all() and b[:, 3].any()
    assert b[:, [0, 1]].all() and not b[:, 4].any()


def test_decision_classification_distinguishes_book_and_open(tmp_path):
    from research.p01.roles import decisions

    q = pd.DataFrame(
        {
            "signal": ["20220104", "20220104", "20220105", "20220105"],
            "t": [1, 1, 2, 2],
            "idx": [5, 6, 7, 8],
            "rank": [1, 2, 1, 2],
            "code": ["AX", "BX", "CX", "DX"],
            "weak": [True, False, False, False],
            "strong": [True, False, False, True],
            "bought": [True, False, True, True],
        }
    )
    nav = pd.DataFrame(
        {"day": ["20220104", "20220105"], "bids": [1, 0], "positions": [0, 1]}
    )
    nav.to_csv(tmp_path / "nav.csv", index=False)
    orders = pd.DataFrame(
        {"signal": ["20220104"], "candidate": [6], "code": ["BX"], "entry": [""]}
    )
    orders.to_csv(tmp_path / "orders.csv", index=False)
    _, plain = decisions.status(q, 0, tmp_path)
    _, strong = decisions.status(q, 12, tmp_path)
    assert list(plain) == ["避弱剔除", "拟买", "收盘有仓", "排序靠后"]
    assert list(strong) == ["避弱剔除", "拟买", "排序靠后", "收盘有仓"]
    orders["entry"] = "20220105"
    orders.to_csv(tmp_path / "orders.csv", index=False)
    with pytest.raises(ValueError, match="订单"):
        decisions.status(q, 0, tmp_path)


def test_factor_contributions_match_all_orderings_including_interaction():
    from itertools import permutations
    from research.p01.roles import factor_effects as f

    # 非线性收益和交叉项使“最先加入”和“最后加入”有不同边际效应。
    value = np.array([0.1, 0.15, -0.1, 0.9, 0.2, 0.21, 0.22, 0.81])
    explicit = []
    for seq in permutations(range(3)):
        diffs = np.zeros(3)
        prior = 0
        for i in seq:
            new = prior | (1 << i)
            diffs[i] = value[new] - value[prior]
            prior = new
        explicit.append(diffs)
    result = f.weights(3) @ value
    assert result == pytest.approx(np.mean(explicit, axis=0))
    assert result.sum() == pytest.approx(value[-1] - value[0])
    for n in (1, 6, 7):
        w = f.weights(n)
        assert w.sum(axis=1) == pytest.approx(np.zeros(n))
        assert w.sum(axis=0) == pytest.approx(np.r_[-1.0, np.zeros(2**n - 2), 1.0])
    with pytest.raises(ValueError):
        f.weights(0)


def test_factor_plan_uses_signal_flags_not_next_open():
    from research.p01.roles import factor_effects as f, policy

    x = SimpleNamespace(
        source="peer",
        items=(None,) * 8,
        p=SimpleNamespace(days=["a", "b", "c"]),
        ids=np.array([[0, 0], [0, 1], [0, 2], [0, 3], [1, 4], [1, 5]]),
        pct=np.array([10.0, 6.0, 9.5, 8.1, 5.5, 5.51]),
        obs=SimpleNamespace(
            flags=np.array([[0], [0], [policy.WEAK], [policy.CONFIRMED], [0], [0]])
        ),
    )
    items, specs, rows = f.matrix(x)

    def first(mask):
        return items[3][specs[mask, 0]].tolist()

    assert len(rows) == len(specs) == 128
    assert first(0) == [0, -1, -1]
    assert first(2) == [2, -1, -1]
    assert first(3) == [1, 5, -1]
    assert first(62) == [3, -1, -1]
    assert first(63) == [1, 5, -1]
    assert first(127) == [3, 5, -1]
    assert first(59) == first(63)
    assert tuple(specs[63, 1:]) == (8, 19)
    assert specs[15, 2] == 0 and specs[31, 2] == 39 and specs[47, 2] == 8

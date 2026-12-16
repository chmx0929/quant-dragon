"""单仓时间边界、名次切换、规则重启及先有业务证据的回归测试。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from research.p01.business_grid.discovery import (
    balance as ba,
    balance_clock as bc,
    balance_focus as bf,
    balance_ties as bt,
    bank,
    rank_changes as rc,
    rank_choose as ch,
    rank_exposure as ex,
    rank_extension as ext,
    rank_misses as misses,
    rank_nearby as near,
    rank_periods as period,
    rank_proof as proof,
    rank_records as rec,
    rank_sources as records,
    rank_precision as switch,
    rank_train as tr,
    rank_uncertainty as ru,
    rank_voters as voters,
    single_rank as sr,
)


def market():
    p = np.array([[0, 0, 0, 0, 0, -1, -1], [1, 1, -1, 1, 1, 1, -1]], np.int16)
    sales = np.array([[3, 4, 6, 7, 6, -1, -1], [2, 4, -1, 5, 6, 7, -1]], np.int32)
    opened = np.array(
        [
            [10.0, 10.0],
            [10.0, 15.0],
            [20.0, 20.0],
            [14.0, 12.0],
            [10.0, 20.0],
            [7.0, 16.0],
            [9.0, 14.0],
        ]
    )
    mark = np.array(
        [
            [12.0, 11.0],
            [9.0, 19.0],
            [11.0, 16.0],
            [19.0, 10.0],
            [12.0, 22.0],
            [13.0, 20.0],
            [12.0, 12.0],
        ]
    )
    return p, sales, opened, mark


def calendar():
    days = np.array(
        ["20230103", "20230131", "20230201", "20230228", "20230301", "20230331"]
    )
    f = pd.DataFrame(
        dict(
            update=days[[0, 1, 3, 5]],
            through=["20221230", *days[[1, 3, 5]]],
            share=[0.5, 0.6, 0.49, 0.51],
            positive=[0.25, 0.250000001, 0.21, 0.35],
            second=[False, True, False, True],
        )
    )
    return days, f


def test_causal_rank_and_portion_thresholds():
    days, z = calendar()
    full, rank = ba.masks(days, z)
    assert rank.tolist() == [False, True, True, False, False, True]
    assert full.tolist() == rank.tolist()
    m, h = tr.masks(days, z)
    assert np.array_equal(m[0], rank) and np.array_equal(h[0], full)
    assert not h[1].any() and h[2:].all()
    assert not m[3].any() and m[4].all()
    assert np.array_equal(
        ba.masks(days, z, (0, 1))[0], [False, False, False, True, True, False]
    )
    assert np.array_equal(
        ba.masks(days, z, (1, 0))[0], [False, False, True, True, False, False]
    )
    z.loc[1, "through"] = "20230201"
    with pytest.raises(ValueError):
        ba.masks(days, z)
    with pytest.raises(ValueError):
        tr.masks(days, z)


def test_branch_preference_fixed_at_close_not_next_day():
    days, z = calendar()
    q = pd.DataFrame({"plan": bf.LOW})
    choices = bf.selected(q, days, z)
    old = q.plan.to_list().index("r1104")
    strong = q.plan.to_list().index("r23400")
    assert choices[old].tolist() == [old, strong, strong, old, old, strong]
    now = bf.selected(q, days[:4], z)
    assert np.array_equal(choices[:, :4], now)
    z.loc[3, "positive"] = 1
    assert np.array_equal(choices[:, :4], bf.selected(q, days, z)[:, :4])


def test_history_prefix_is_stable_with_an_open_position():
    args = market()
    rules = np.array([[0, 1, 1, 1, -1, -1, -1]], np.int16)
    high = np.array([[False, True, True, True, False, False, False]])
    actual = tr.simulate(rules, high, *args, 0, 7)
    assert actual[0][0] == pytest.approx([1, 0.95, 1.05, 1.2, 1.32, 0.96, 0.96])
    assert actual[1][0].tolist() == [0, 0, 0, 1, 1, 2, 2]
    assert actual[2][0].tolist() == [0, 0, 0, 1, 1, 1, 1]
    p, s, o, m = args
    future = s.copy()
    future[0, 0] = 7
    shorter = tr.simulate(
        rules[:, :3], high[:, :3], p[:, :3], future[:, :3], o[:3], m[:3], 0, 3
    )
    for a, b in zip(actual, shorter, strict=True):
        assert np.array_equal(a[:, :3], b)


def test_unavailable_no_replacement_and_no_overnight_switch():
    p, s, o, m = market()
    s[0, 0] = -1
    rules = np.array([[0, 1, 1, -1, -1, -1, -1]], np.int16)
    high = np.ones_like(rules, bool)
    nav, count, win = tr.simulate(rules, high, p, s, o, m, 0, 7)
    assert nav[0, 1] == 1.0
    assert count[0, 3] == 0 and nav[0, 2] == pytest.approx(0.8)
    assert count[0, -1] == 1 and win[0, -1] == 0


def test_independent_event_replay_and_omission_paths():
    prices = market()
    p = np.array([0, 1, 1, 1, 0, 1, 0], np.int16)
    high = np.array([False, True, True, True, False, False, False])
    starts = np.array([0, 1, 2, 3, 0, 2], np.int32)
    ends = np.array([7, 7, 6, 7, 2, 3], np.int32)
    result = period.calculate(p, high, *prices, starts, ends)
    for i, (a, b) in enumerate(zip(starts, ends, strict=True)):
        nav = tr.simulate(p[None], high[None], *prices, a, b)
        assert np.allclose(result[i], bank.observe(*nav, 0, b - a)[0])
    loss = np.array([[[-1, -1]], [[0, 0]], [[0, 1]]])
    stress = misses.stress(p, high, *prices, 0, loss)
    assert np.allclose(stress[0], result[0])
    assert np.allclose(stress[2], result[0])
    altered = p.copy()
    altered[0] = -1
    again = tr.simulate(altered[None], high[None], *prices, 0, len(p))
    assert np.allclose(stress[1], bank.observe(*again, 0, len(p))[0])
    tx = rc.recheck(
        p, high, prices, 0, np.array([str(i) for i in range(7)]), ["a", "b"], result[0]
    )
    assert tx[0]["entry"] == "1" and tx[0]["exit"] == "3" and tx[1]["signal"] == "3"


def test_each_family_gets_a_vote_and_ties_get_half():
    raw = np.array(
        [
            [[4, 2, 1.0, 0.0]] * 5,
            [
                [4, 3, 1.0, 0.0],
                [4, 3, 1.0, 0.0],
                [4, 1, 1.0, 0.0],
                [4, 2, 1.0, 0.0],
                [3, 3, 1.0, 0.0],
            ],
        ]
    )
    result = proof.aggregate(raw, np.array(list("SSCRR")))
    assert result["share"] == 0.5 and not result["second"]
    assert (result["S"], result["C"], result["R"]) == (2, 1, 1)
    result = proof.aggregate(np.zeros_like(raw), np.array(list("SSCRR")))
    assert not result["second"] and np.isnan(result["positive"])
    counts = near.counts(raw[:, :, None, None, :])[:, 0, 0, :]
    assert np.array_equal(counts[:, 0], [1, 1, 1, 1, 0])
    assert np.array_equal(counts[:, 1], [1, 1, 0, 0.5, 0])


def test_previous_rank_switch_does_not_enter_holding():
    value = np.array([[0.55, 0.56, 0.51, 0.45, np.nan]])
    a = switch.triggers(value, np.arange(0, 10, 2), 10, 55, 45, 1)
    assert a[0].tolist() == [
        False,
        False,
        False,
        True,
        True,
        True,
        True,
        False,
        False,
        False,
    ]
    d, c = calendar()
    j = near.delayed(d, c["update"].to_numpy(), (1, 0))
    assert np.isnan(near.observed(np.arange(4), j)[0])
    with pytest.raises(ValueError):
        switch.triggers(value, np.arange(5), 6, 45, 55, 0)


def test_group_weight_not_method_count_weight():
    points = np.array([[0.1, 0.2], [0.3, 0.4], [1.0, 0.6]])
    ok = np.array([[True, False], [True, False], [True, True]])
    assert ex.average(points, ok, [[0, 1], [2]]).tolist() == pytest.approx([0.6, 0.6])
    days, z = calendar()
    a = z.rename(columns={"update": "signal"}).assign(scheme=0)
    b = a.assign(scheme=1, share=0.75, positive=0.01)
    _, m, h = voters.signals(days, pd.concat([a, b], ignore_index=True))
    assert m[3].all() and not h[3].any()
    assert np.array_equal(m[4], m[3]) and np.array_equal(h[4], h[0])
    assert np.array_equal(m[5], m[0]) and np.array_equal(h[5], h[3])


def test_record_ends_are_exclusive_and_no_fake_first_trade():
    first = np.array([[1.0, 1.1, 0.8, 1.2, 1.3, 1.9]])
    count = np.array([[0, 0, 1, 1, 2, 3]])
    wins = np.array([[0, 0, 0, 0, 1, 2]])
    a = rec.reverse(first, count, wins, np.array([0, 4, 5]), np.array([2, 4, 6, 0]))
    assert (a[:, 0] == 0).all() and (a[:, :, 2] == 0).all()
    assert np.allclose(a[:, 1, 1], bank.observe(first, count, wins, 0, 4))
    assert np.allclose(a[:, 2, 0], bank.observe(first, count, wins, 3, 5))
    assert np.isnan(rec.scores(a)[0, 0, 0])
    x = np.array([[[5.0, 2.0, 3.0, 8.0]]])
    assert ch.values(x)[0, 0] == pytest.approx([10 / 3, 2, 5, 8])


def test_weights_do_not_rebalance_until_sell():
    nav = np.array([1.0, 1.2, 0.9, 1.05, 1.05, 1.3, 1.6])
    owner = np.array([-1, 0, 0, 0, -1, 4, 4])
    ratios = np.array([[0.5, 1.0, 1.0, 1.0, 1.0, 0.5, 0.5], [1.0] * 7])
    values = ru.weight_paths(ratios, owner, nav)
    assert values[0] == pytest.approx(
        [1.0, 1.1, 0.95, 1.025, 1.025, 1.025 * 1.3 / 1.05, 1.025 * 1.6 / 1.05]
    )
    assert np.allclose(values[1], nav)
    assert np.allclose(ex.forward(ratios, owner, nav)[:, 0], values[:, -1])
    result = period.deepest(values[0], np.arange(len(nav)))
    assert (result["high"], result["low"], result["recovered"]) == (1, 2, 5)
    assert period.deepest(nav[:3], np.arange(3))["recovered"] == ""


def test_rounding_tie_break_key_and_different_shapes():
    values = np.array([[0.1, 0.1 + 3.0e-14, 0.09, 0.08, 0.05, 0.02]])
    types = np.array([0, 0, 1, 2, 3, 4])
    key = np.arange(6)
    equal = bt.top5(values, types, key, 1.0e10)
    assert equal[0].tolist() == [0, 2, 3, 4, 5]
    reversed0 = bt.top5(values, types, key[::-1], 1.0e10)
    assert reversed0[0, 0] == 1 and reversed0[0, 1] == 2
    v = np.stack([values, values])
    matched = bt.select(v, types, 0, 0.08, 0, False, key, 1.0e10)
    assert np.array_equal(matched, [[0, 0], [2, 2]])
    assert (bt.select(v, types, 0, 0.5, 0, False, key, 1.0e10) == -1).all()
    with pytest.raises(ValueError):
        with bt.use([1, 1], 10):
            pass


def test_off_days_never_index_last_expert():
    shape = np.array([[[1, 1, -1], [0, -1, 1]]])
    active = np.ones((1, 2, 3), bool)
    assert sr.prepare(np.array([[0, 0]]), shape, active, 0).tolist() == [[1, 1, -1]]
    chosen = np.array([[0, -1, 0]])
    valid = np.zeros_like(chosen)
    output, full = ch.apply(
        chosen,
        valid,
        shape,
        active,
        np.array([[0, 0]]),
        np.array([[False, False, True]]),
        np.array([[False, True, True]]),
    )
    assert output.tolist() == [[1, -1, 1]] and full.tolist() == [[False, True, True]]


def test_market_classes_and_incomplete_conditional_history():
    assert bc.branch("仅反侧", True) == "全段"
    assert bc.branch("仅反侧", False) == "反侧"
    assert bc.branch("只开反侧", True) == "空仓"
    assert bc.branch("双边", True) == "正侧"
    margin, total = bc.combine(
        np.array([1.0, 2.0, 3.0]),
        np.array([np.nan, 3.0, 1.0]),
        np.array([0.0, 20.0, 10.0]),
        20.0,
    )
    assert np.allclose(margin, [0, 0.5, 1 / 3])
    assert np.allclose(total, [1.0, 2.5, 7 / 3])
    with pytest.raises(ValueError):
        bc.combine(np.array([0.0]), np.array([1.0]), np.array([0.0]), 0.0)


def test_account_proof_rejects_same_day_sale():
    p = SimpleNamespace(
        days=["0", "1", "2"],
        pos={"2": 2},
        open=np.ones((3, 1)),
        aopen=np.ones((3, 1)),
        halted=np.zeros((3, 1), bool),
        valid=np.ones((3, 1), bool),
        floor=np.zeros((3, 1)),
        ceiling=np.full((3, 1), 2.0),
    )
    risk = SimpleNamespace(all=np.zeros((3, 1), bool), morning=np.zeros((3, 1), bool))
    b = SimpleNamespace(a=SimpleNamespace(p=p, risk=risk))
    y = pd.DataFrame([dict(j=0, t=0, entry="1", exit_signal="1", exit="2", net=0.0)])
    ext.verify_deals(b, y)
    p.pos["2"] = 1
    with pytest.raises(ValueError, match="时点"):
        ext.verify_deals(b, y)
    risk.morning[1, 0] = True
    with pytest.raises(ValueError, match="不可执行"):
        ext.verify_deals(b, y)


def test_position_hash_is_invariant_to_integer_storage():
    a, b, *_ = market()
    assert records.checksum([(a, b)]) == records.checksum([(a.astype(np.int64), b)])
    b[0, 2] += 1
    assert records.checksum([(a, b)]) != records.checksum([(b, a)])

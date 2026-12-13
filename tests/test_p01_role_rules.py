"""不读取本机行情。验证角色联动时点、状态、开盘受阻和独立现金路径。"""

from math import sqrt

import numpy as np
import pytest

from research.p01.roles import group, policy, portfolio, stress, uncertainty
from research.concept_roles.rotation import candidates
from research.concept_roles.rotation.common import COST


def relation():
    names = np.array([[0, 1, 2, 3], [0, 1, 2, 3], [0, 1, 2, 3]], np.int32)
    roles = np.array([[1, 3, 12, 0], [0, 3, 4, 8], [15, 2, 4, 8]], np.int16)
    days = np.array([1, 3, 5], np.int32)
    invalid = np.full((10, 4), -1, np.int32)
    return names, roles, days, invalid


def test_historical_relation_never_backfills_new_core_or_stale_identity():
    cols, masks, times, bad = relation()
    signals = np.array(
        [[1, 0], [2, 0], [4, 0], [5, 0], [6, 0], [7, 0], [8, 0]], np.int32
    )
    bad[7:, 0] = 7
    r = group.relations(cols, masks, times, bad, signals, 1, 120)
    assert r.tolist() == [
        [-1, -1, -1],
        [0, 1, 1],
        [0, 1, 3],
        [0, 1, 4],
        [2, 15, 1],
        [-1, -1, -1],
        [-1, -1, -1],
    ]
    short = group.relations(cols, masks, times, bad, signals, 1, 2)
    assert short[2].tolist() == [1, 0, 1]  # 过期的核心身份不可用，仍可观察最近普通同群
    assert group.relations(cols, masks, times, bad, signals, 0, 2)[3].tolist() == [
        2,
        15,
        0,
    ]
    # 同轮兼任，同日不同轮的龙头和中军不能拼为一个双角色。
    records = np.array(
        [[1, 0, 0, 1, 0, 1], [1, 0, 1, 2, 0, 1], [3, 0, 2, 3, 0, 2]], np.int32
    )
    assert candidates.latest(records, 5, 1, 0, 6)[:, 0].tolist() == [-1, -1, -1, 2, 2]


def test_own_stock_never_confirms_a_peer_signal_or_counts_twice():
    cols = np.array([[0, 1, 2, 3, 4]], np.int32)
    masks = np.array([[15, 1, 12, 12, 4]], np.int16)
    times = np.array([1], np.int32)
    bad = np.full((6, 5), -1, np.int32)
    state = np.ones((6, 5), np.int8)
    state[2, 0] = 3
    state[2, 1] = 3
    state[3, 1] = 2
    state[4, 1] = 0
    ret = np.zeros((6, 5))
    ret[3:] = [-0.09, 0.02, -0.02, -0.02, 0.005]
    ids = np.array([[2, 0]], np.int32)
    rel = np.array([[0, 15, 1]], np.int32)
    flags, flow = group.behavior(ids, rel, cols, masks, times, bad, state, ret, 2, 0.01)
    assert flow[0, 1, :6].tolist() == [1, 0, 3, 2, 4, 3]
    assert flags[0, 0] & group.F["sealed"]
    for k in (
        "lost_seal",
        "failed_touch",
        "no_seal",
        "either_weak",
        "both_weak",
        "new_weak",
    ):
        assert flags[0, 1] & group.F[k]
    assert not flags[0, 2] & group.F["no_seal"]
    assert flags[0, 2] & group.F["persist_weak"]
    other = stress.segments(ids, rel, cols, masks, times, bad, state, ret)
    np.testing.assert_array_equal(
        stress.weakness(other), (flags[:, : other.shape[1]] & policy.WEAK) > 0
    )
    # 明天变动不改变今天；昨封者停牌不能误作断板。
    state[3, 1] = 0
    updated, _ = group.behavior(ids, rel, cols, masks, times, bad, state, ret, 2, 0.01)
    assert updated[0, 0] == flags[0, 0]
    assert not updated[0, 1] & (policy.LOST | policy.FAIL | group.F["no_seal"])


def test_one_remaining_sealed_leader_prevents_group_failure():
    cols, roles, times, bad = relation()
    roles[0] = [0, 1, 1, 8]
    q = np.ones((10, 4), np.int8)
    q[2, 1:3] = [2, 3]
    flags, n, _, sealed, failed = group.measure(
        2, 0, 0, cols, roles, times, bad, q, np.zeros_like(q, float), 2, 0.01
    )
    assert (n[0], sealed, failed) == (2, 1, 1)
    assert flags & policy.SEAL and not flags & (policy.FAIL | group.F["no_seal"])


@pytest.mark.parametrize(
    "pct,valid", [(6.0, False), (6.01, True), (9.5, True), (9.501, False)]
)
def test_chasing_limits_are_strict_on_lower_inclusive_on_upper(pct, valid):
    assert policy.initial_buy(25, pct, 0, False) == valid


def test_hold_override_is_separate_from_role_and_ordinary_exits():
    def test(sell, ordinary=0, trail=False, late=False, weak=0, hold=False, age=1):
        return policy.sell_now(
            sell, ordinary, trail, late, weak, hold, age, 0.01, False, False
        )[0]

    assert test(19, ordinary=7) == 0
    assert test(0, ordinary=7) == 1
    assert test(8, ordinary=7, weak=policy.WEAK) == 1
    assert test(19, weak=policy.WEAK) == 4
    assert test(19, weak=policy.WEAK, hold=True) == 4
    assert test(19, late=True, age=4) == 3
    assert test(39, weak=policy.WEAK) == 0
    assert policy.independent(9, 25, 19) == (0, 25, 39)


def test_hold_suppresses_trailing_before_rule_combination():
    # 情绪保护在 sell_dates 进入逐项规则以前作用于回撤和到期。
    ids = np.array([[0, 0]], np.int32)
    flags = np.zeros((1, 15), np.int64)
    closes = np.array([[10.0], [10.0], [9.3], [9.4], [9.6], [9.9]])
    held = np.zeros_like(closes, dtype=bool)
    held[2, 0] = True
    mask = np.zeros_like(closes, dtype=np.int16)

    def dates():
        return policy.sell_dates(
            ids, flags, mask, held, False, closes * 0, closes, closes, held
        )

    assert dates()[0][0, 0, 19] == 3
    flags[0, 2] = policy.WEAK
    assert dates()[0][0, 0, 19] == 2
    assert dates()[1][0, 0, 19] == 4
    assert dates()[0][0, 0, 39] == 3


def scenario(buy=0):
    # 第 0 日发起买入。第 1 日除权后按 5*2 买入。第 2 日跌停无法卖出。第 3 日卖出。
    n = 6
    quotes = np.ones((n, 1, 5))
    quotes[:, 0, 1] = [10, 10, 10, 11, 11, 11]
    quotes[:, 0, 2] = [10, 10, 9, 11, 11, 11]
    quotes[:, 0, 0] = [10, 10, 0, 11, 11, 11]
    quotes[:, 0, 4] = 0
    ids = np.array([[0, 0], [2, 0], [3, 0]], np.int32)
    pct = np.array([6.9] * 3)
    plan = np.array([[0, -1, 1, 2, -1, -1]], np.int32)
    confirm = np.full((3, len(policy.BUYS)), 300, np.int32)
    cue = np.full((3, 3, 1), n, np.int32)
    cue[0, 0, 0] = 1
    cue[0, 1, 0] = 2
    cue[0, 2, 0] = 3
    cause = np.ones_like(cue)
    items = (quotes, ids, pct, plan, confirm, cue, cause, policy.DELAY)

    def run():
        trace = np.zeros((n, 10))
        tx = np.full((n, 10), -1.0)
        result = portfolio.account(
            items, 0, buy, 0, 0, n, sqrt(1 - COST), True, trace, tx
        )
        return trace, tx, result

    return items, run


def test_orders_cannot_spend_pending_cash_sell_locked_limit_or_lose_factor():
    items, run = scenario()
    daily, ledger, r = run()
    assert tuple(ledger[0, [0, 3, 4, 5]]) == (0, 1, 1, 3)
    assert ledger[1, 0] == 2 and ledger[1, 3] == 4
    assert daily[2, 8] == 1 and daily[3, 5] == 0 and daily[3, 6] == 1
    assert daily[3, 0] == pytest.approx(1.1 * (1 - COST))
    assert r[2] == 1 and r[3] == 1
    assert r[7] == 1 and r[8] == 1
    assert not np.any((daily[:, 5] > 0) & (daily[:, 6] > 0))
    items[0][1, 0, 4] = 300
    _, ledger, r = run()
    assert ledger[0, 9] == 3 and ledger[0, 3] < 0 and r[6] >= 1


def test_confirmation_delay_release_and_no_same_day_substitution():
    items, run = scenario(buy=15)
    _, lots, _ = run()
    assert tuple(lots[0, [1, 3, 4, 5]]) == (1, 2, 2, 3)
    items[4][0, 15] = -99999
    _, lots, out = run()
    assert lots[0, 9] == 1 and out[10] == 1
    assert tuple(lots[1, [0, 1, 3]]) == (1, 3, 4)


def test_joint_plan_is_prefix_only_and_opening_limit_is_not_screening():
    ranks = np.array([[0, 0], [1, 0], [2, 0]], np.int32)
    ids = np.array([[1, 0], [1, 1], [2, 0]], np.int32)
    vals = np.array([7.0, 8.0, 8.0])
    tags = np.array([[-1, -1, -1], [0, 15, 1], [-1, -1, -1]], np.int32)
    flags = np.zeros((3, 3), np.int64)
    flow = np.zeros((3, 3, 14))
    risk = np.zeros((4, 2), bool)
    a = policy.plans(ranks, ids, vals, tags, flags, flow, risk, 4)
    assert a[:, 1].tolist() == [0, 1, 1]
    risk[2] = True
    tags[2] = [1, 15, 0]
    flags[:, 1:] = policy.CRASH
    b = policy.plans(ranks, ids, vals, tags, flags, flow, risk, 4)
    assert np.array_equal(a[:, :2], b[:, :2])


def test_block_sampling_is_paired_and_deterministic():
    x = np.array([0.007] * 53)
    values = uncertainty.resampled(x, 10, n=50)
    assert values["p025"] == pytest.approx(values["p975"])
    assert values["annual"] == pytest.approx(np.expm1(0.007 * 242))
    with pytest.raises(ValueError):
        uncertainty.resampled(x, 60)

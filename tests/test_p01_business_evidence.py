"""业务、同群与账户边界。只使用人造数据，不读取行情或外部服务。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from config import fees
from research.p01.business_grid import (
    audit,
    by_strategy,
    capacity,
    champions,
    design,
    events,
    financial_labels,
    full_cross,
    halt,
    pairwise,
    receipts,
    relevance,
    search,
    summarize,
)
from research.p01.roles import group


def test_disclosure_windows_freeze_common_periods():
    assert receipts.window("20240430") == "20230630"
    assert receipts.window("20240501") == "20231231"
    assert receipts.window("20240831") == "20231231"
    assert receipts.window("20240901") == "20240630"


def test_disclosure_rank_excludes_today_future_wrong_members_and_uses_smaller_code():
    period = "20231231"
    records = [
        dict(period=period, k=1, code=c, announced=ann, ratio=ratio, bz_sales=amount)
        for c, ann, amount, ratio in [
            ("B", "20240410", 50, 0.05),
            ("C", "20240410", 22, 0.1),
            ("D", "20240410", 10, 0.09),
            ("A", "20240414", 50, 0.05),
            ("E", "20240420", 5, 0.1),
            ("F", "20240422", 80, 0.01),
        ]
    ]
    records.append(
        dict(
            period=period,
            k=2,
            code="G",
            announced="20240401",
            ratio=1.0,
            bz_sales=900.0,
        )
    )
    cases = pd.DataFrame(
        [
            dict(day=d, k=1, code=c, period=period)
            for d in ("20240420", "20240421", "20240422", "20240423")
            for c in "ABCDEFG"
        ]
    )
    ranks = receipts.ranked(pd.DataFrame(records), cases).set_index(["day", "code"])
    assert ("20240420", "E") not in ranks.index
    assert "G" not in ranks.index.get_level_values(1)
    assert ranks.loc[("20240420", "A"), "sales_cut"] == 0
    assert not ranks.loc[("20240420", "A"), "is_front"]
    assert (
        ranks.loc[("20240421", "A"), "is_front"]
        and not ranks.loc[("20240421", "A"), "is_main"]
    )
    assert ranks.loc[("20240421", "B"), "sales_rank"] == 2
    assert ranks.loc[("20240421", "C"), "is_main"]
    assert ranks.loc[("20240422", "A"), "comparables"] == 5
    assert not ranks.loc[("20240423", "A"), "is_front"]
    assert ranks.loc[("20240423", "F"), "is_front"]


@pytest.mark.parametrize("n,cut", [(4, 0), (5, 1), (10, 1), (11, 2), (21, 3), (50, 3)])
def test_front_limit(n, cut):
    candidates = pd.DataFrame(
        dict(k=0, period="20231231", code=[f"{i:05}" for i in range(n)], day="20240501")
    )
    evidence = candidates.drop(columns="day").assign(
        announced="20240430", ratio=0.05, bz_sales=100.0
    )
    r = receipts.ranked(evidence, candidates)
    assert r.is_front.sum() == cut
    assert r.is_front.tolist() == [i < cut for i in range(n)]


def test_exact_labels_do_not_accept_investment_income_or_bare_mentions():
    assert financial_labels.proof("金属铜", "铜", ()) == "铜"
    assert financial_labels.proof("金属铜", "其他业务收入（铜）", ("铜",)) == ""
    assert financial_labels.proof("锂电池概念", "锂电池投资收益", ("锂电池",)) == ""
    assert financial_labels.proof("光伏概念", "非光伏行业", ("光伏",)) == ""
    assert financial_labels.proof("磷化工", "磷酸铁锂", ("磷酸",)) == ""
    assert financial_labels.proof("家用电器", "国家电网", ("家电",)) == ""
    assert relevance.mentioned_only(
        "期货概念", "期货", "为期货公司提供中间介绍", "为", "公司提供中间介绍"
    )
    assert relevance.mentioned_only("先进封装", "封装", "芯片封装", "芯片", "")
    assert not relevance.mentioned_only(
        "先进封装", "先进封装", "先进封装", "型", "产品"
    )


def test_same_theme_witness_requires_another_observable_continuous_member():
    signal = np.array([[4, 0], [5, 0]], np.int32)
    rel = np.array([[0, 1, 1], [-1, -1, -1]], np.int32)
    cols = np.array([[0, 1, 2, 3, 4, -1]], np.int32)
    times = np.array([3], np.int32)
    invalid = np.full((6, 5), -1, np.int32)
    invalid[4, 2] = 3
    state = np.ones((6, 5), np.int8)
    state[4, 3] = 0
    member = np.array([[1, 0, 1, 1, 0], [1, 1, 0, 0, 1]], bool)
    count, other = relevance.peers_in_theme(
        np.array([0, 0, 1]),
        np.array([0, 1, 1]),
        signal,
        rel,
        cols,
        times,
        invalid,
        state,
        member,
    )
    assert count.tolist() == [0, 2, 0] and other.tolist() == [-1, 1, -1]
    waves = group.relations(
        cols,
        np.ones_like(cols),
        times,
        invalid,
        np.array([[3, 0], [4, 0], [5, 0]], np.int32),
        1,
        1,
    )
    assert waves[:, 0].tolist() == [-1, 0, -1]


def test_rounding_upper_limit_and_sell_constraints():
    p = SimpleNamespace(
        open=np.array([[10.30]]),
        pre_close=np.array([[10.01]]),
        floor=np.array([[9.01]]),
        ceiling=np.array([[11.01]]),
        valid=np.array([[True]]),
        bounded=np.array([[True]]),
        halted=np.array([[False]]),
    )
    assert audit.valid_open(p, 0, 0, 300)
    p.open[0, 0] = 10.32
    assert not audit.valid_open(p, 0, 0, 300)
    p.open[0, 0] = 10.01
    assert not audit.valid_open(p, 0, 0, 0)
    p.open[0, 0] = 9.01
    assert audit.valid_open(p, 0, 0, 0) and not audit.valid_open(p, 0, 0)
    p.halted[0, 0] = True
    assert not audit.valid_open(p, 0, 0, 0)


def test_volume_lot_constraint_and_first_exact_day():
    quotes = np.full((1, 1), 8000.0)
    assert capacity.available(quotes, 0, 0, "20250115", 0.05) == 100
    assert capacity.available(quotes, 0, 0, "20250116", 0.05) == 400
    assert np.isinf(capacity.available(quotes, 0, 0, "20250116", None))
    code = "600000.SH"
    n = capacity.max_lot(10000.0, 10.0, code)
    assert n == 900 and fees.buy_cash(n * 10.0, code) <= 10000 < fees.buy_cash(
        (n + 100) * 10.0, code
    )


def test_l1_does_not_abandon_open_trade_and_blocks_after_recovery():
    h = pd.DataFrame(
        dict(
            day=["01", "02", "03", "04"],
            nav=[1.0, 0.60, 0.75, 1.5],
            positions=[0, 1, 0, 0],
            buys=[0, 1, 0, 1],
            sells=[0, 0, 1, 1],
            missed=0,
            delayed=0,
            missing=0,
        )
    )
    o = pd.DataFrame(dict(signal=["01", "03"], net=[-0.25, 1.0]))
    result = halt.stopped(h, o)
    assert result["stop_day"] == "02" and result["flat_day"] == "03"
    assert result["limited_equity"] == 0.75 and result["blocked"] == 1
    assert result["limited_n"] == 1 and result["limited_dd"] == pytest.approx(0.4)


def test_large_grid_multiplicities_and_no_ineligible_best():
    b, s = design.grid("strategy")
    offsets, bounds, ids = by_strategy.categories(b, s)
    assert (
        len(offsets) == 743
        and len(bounds) == 49
        and sorted(ids.tolist()) == list(range(len(s)))
    )
    assert (
        sum(int(v) for v in np.diff(offsets)) * int(bounds[-1]) * len(full_cross.STOCKS)
        == 2401339122000
    )
    assert full_cross.STOCKS[full_cross.DEFAULT] == design.STOCK0
    data = np.array(
        [
            [
                [20.0, 0.21, 4.0, 7.0, 90, 60, 42, 20, 15, 10],
                [22.0, 0.35, 5.0, 9.0, 100, 70, 30, 20, 18, 10],
            ]
        ]
    )
    out = pairwise.matrix(
        data,
        np.array([0, 0]),
        np.array([0, 1]),
        5,
        np.array([0, 2]),
        np.array([0, 2]),
        np.array([0, 1]),
        13.0,
        0.22,
        0.56,
    )
    assert out[1][0, 0].tolist() == [5] * 5
    assert out[2][0, 0].tolist() == [1, 0, 0, 0, 0]
    assert out[3][0, 0].tolist() == [2, 2, 4]
    assert len(search.NAMES) == 5


def test_neighbors_inherit_original_legacy_bounds_and_no_illegal_sell():
    b = np.array(design.BUY0)
    b[6] = 1
    s = np.array(design.SELL0)
    info, buys, sells = champions.neighbors(b, s)
    assert not set(info.axis) & {"low", "high", "gap", "tp", "sl"}
    assert 23 not in sells[:, 0] and (buys[:, 3:6] == b[3:6]).all()
    assert ((buys != b).sum(axis=1) + (sells != s).sum(axis=1) == 1).all()
    s[4:] = (5, 7)
    _, _, sells = champions.neighbors(b, s)
    assert all(tuple(x) in set(design.sells()) for x in sells[:2])
    with pytest.raises(ValueError):
        summarize.parameters(
            pd.DataFrame([dict(stock_id=-1, buy_id=0, sell_id=0)]),
            *design.grid("fixed"),
        )


def test_daily_cpu_replay_crosses_cuts_and_reopens_only_next_day():
    n = 6
    b = np.array(design.BUY0)
    s = np.array([21, 5, 4, 0, 0, 0], np.int32)
    signals = np.array([[0, 0], [3, 0]], np.int32)
    p = np.array([7.0, 8.0])
    sorts = np.tile(np.array([0, 1], np.int32), (4, 1))
    inputs = (
        signals,
        p,
        sorts,
        np.ones((14, 2)),
        np.ones((2, 31, 2), bool),
        np.full((2, 31), 950, np.int32),
        np.zeros((2, 3)),
        np.zeros(31, np.int32),
        np.zeros((2, 8)),
        n,
        False,
    )
    mark = np.array([100.0, 120.0, 80.0, 91.0, 90.0, 95.0])[:, None]
    opens = np.array([100.0, 100.0, 110.0, 90.0, 90.0, 92.0])[:, None]
    exits = (
        signals,
        np.zeros((2, 9), np.int8),
        np.zeros((2, 10), np.int64),
        np.zeros(n, bool),
        mark,
        opens,
        np.zeros((n, 1), bool),
        np.arange(n, dtype=np.int32)[:, None],
        n,
    )
    path = np.zeros(n)
    out = summarize.account(b, s, inputs, exits, mark, 0, np.array([1, 4]), 1.0, path)
    assert path.tolist() == pytest.approx([1.0, 1.2, 0.8, 0.9, 0.9, 0.95])
    assert out == pytest.approx((0.95, 1.0 - 0.8 / 1.2, 1.2, 0.9, 1, 0, 0, 0, 1, 0))
    assert events.first_exit(s, 0, *exits) == (2, 3, 6)

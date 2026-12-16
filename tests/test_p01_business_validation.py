"""新增形态、旧卖点、风险场景间复用和账户截点的独立小样本。"""

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid import (
    annual,
    carry,
    design,
    extra_transfer,
    full_cross,
    historical_exits as ex,
    paired_cross,
    proof_axes,
    risk_together,
    technical_check,
)


def test_pairs_do_not_split_a_seller_family():
    parts = list(paired_cross.slices([0, 50, 100, 550, 600, 750, 950, 1000]))
    assert parts == [(0, 2), (2, 4), (4, 7)]
    assert list(paired_cross.slices([0])) == []
    with pytest.raises(ValueError, match="显存"):
        list(paired_cross.slices([0, 501]))


def make_tape(a, indices):
    # col 3 为金额。仅一项分支额外证券的金额低于线上门槛
    df = pd.DataFrame({"j": [0, 1, 2], "amount": [1.0, 0.89, 1.6]}).loc[indices]
    n = len(indices)
    signals = np.stack([np.zeros(n, int), df.j], axis=1)
    flags = np.ones((n, 3), int)
    matrix = np.array(
        [[1, 1, 1.2, r.amount, 790.0, 0.75, 40.0, 50.0] for r in df.itertuples()]
    )
    args = (
        signals,
        np.ones(n),
        np.tile(np.arange(n), (4, 1)),
        np.ones((14, n)),
        np.ones((2, 31, n)),
        np.zeros((n, 31)),
        np.zeros((n, 3)),
        None,
        matrix,
    )
    return SimpleNamespace(
        a=a,
        stock=True,
        mode="joint_fin",
        df=df,
        signals=signals,
        flags=flags,
        ordinary=flags.copy(),
        rel=flags.copy(),
        buy_args=args,
    )


def test_only_reuse_identical_decision_sets(monkeypatch):
    a = object()
    x = make_tape(a, [0, 1, 2])
    y = make_tape(a, [0, 2])
    second = list(design.STOCK0)
    second[3] = 0.8
    monkeypatch.setattr(full_cross, "STOCKS", [design.STOCK0, tuple(second)])
    assert risk_together.shared(x, y).tolist() == [True, False]
    assert risk_together.shared(y, x).tolist() == [True, False]
    y.buy_args[2][1] = [1, 0]
    with pytest.raises(ValueError, match="排序"):
        risk_together.shared(x, y)
    y.buy_args[2][1] = [0, 1]
    y.buy_args[6][0, 1] = 10.0
    with pytest.raises(ValueError, match="拟单"):
        risk_together.shared(x, y)


def long_prices(n=100):
    prices = np.full((n, 1), 10.0)
    prices[55:, 0] = 11.5
    marks = np.full_like(prices, 10.0)
    off = np.zeros(n, bool)
    offer = np.arange(n, dtype=np.int32)[:, None]
    offer[56:59] = 59
    stocks = (
        prices,
        marks,
        np.zeros_like(prices),
        marks,
        marks,
        marks,
        marks,
        marks,
        off,
        np.full(n, 35.0),
        off.copy(),
        offer,
    )
    z = np.zeros_like(prices)
    return stocks, (z, z, z)


def test_historical_take_profit_allows_long_hold_and_next_sellable_open():
    stocks, groups = long_prices()
    s = np.zeros((3, 15), np.int32)
    s[:, 5] = -2
    s[0, 6] = 15
    s[1, 6] = 16
    s[2, 9] = 4
    indices = np.arange(3, dtype=np.int32)
    got = ex.exits.py_func(
        s,
        indices,
        np.array([[0, 0]], np.int32),
        np.array([0], np.int32),
        stocks,
        groups,
        100,
    )
    assert got.tolist() == [[59, 59, 59], [100, 100, 100], [6, 7, 8]]
    # 收盘第 55 日已到 15%。若就在这天截样不能预认未来一笔卖出。
    assert ex.exits.py_func(
        s[:1],
        indices,
        np.array([[0, 0]], np.int32),
        np.array([0], np.int32),
        stocks,
        groups,
        56,
    ).tolist() == [[56] * 3]


def test_market_and_hard_stop_precede_protection():
    stocks, groups = long_prices()
    args = (0, 30, 0, 0, 10.0, 4, -0.05, stocks, groups)
    spec = np.array(ex.BASE)
    stocks[-2][30] = True
    spec[7] = 5
    assert ex.reason.py_func(spec, *args) == 2
    stocks[8][30] = True
    assert ex.reason.py_func(spec, *args) == 1
    stocks[8][30] = False
    spec[7] = 0
    spec[9] = 2
    assert ex.reason.py_func(spec, *args) == 0
    spec[5] = -2
    assert ex.reason.py_func(spec, *args) == 10


def test_exposure_includes_unclosed_trade_and_omits_cancelled_plan():
    h = pd.DataFrame(
        dict(
            day=["20241226", "20241227", "20241230", "20241231"], positions=[1, 0, 0, 1]
        )
    )
    o = pd.DataFrame(
        dict(entry=["20241226", None, "20241231"], exit=["20241227", None, None])
    )
    assert extra_transfer.duration(h, o) == dict(
        hold_days=1.0, max_days=1, max_calendar=1
    )
    h.loc[2, "positions"] = 1
    with pytest.raises(ValueError, match="持仓"):
        extra_transfer.duration(h, o)


def test_technical_reference_has_no_future_and_respects_strict_cutoffs():
    p = SimpleNamespace(
        adj=np.full((80, 1), 10.0),
        pct=np.zeros((80, 1)),
        amount=np.full((80, 1), 100000.0),
    )
    p.adj[67] = 10.6
    p.amount[67] = 125000.0
    p.pct[67] = 5.5
    r = SimpleNamespace(
        t=67, j=0, amount=1.25, tail=0.75, score=40, count=50, rising=2, strength=0.03
    )
    assert not technical_check.decide(p, r, dict(form="B"))
    p.pct[67] = 5.501
    assert technical_check.decide(p, r, dict(form="B"))
    p.adj[68:] = 200.0
    p.amount[68:] = 0.0
    assert technical_check.decide(p, r, dict(form="B14", minimum=2))
    assert not technical_check.decide(p, r, dict(form="B14", minimum=3))


def test_revenue_ranking_ignores_source_headers_but_keeps_other_business():
    rows = pd.DataFrame(
        {
            "bz_item": ["行业", "产品", "合计", "其他业务", "家电产品", "化工行业"],
            "bz_sales": [100, 100, 100, 25, 55, 20],
        }
    )
    valid = proof_axes.business_rows(rows)
    assert valid.bz_item.tolist() == ["其他业务", "家电产品", "化工行业"]
    assert valid.bz_sales.max() == 55


def test_revenue_leader_minimum_and_largest_independent():
    rows = pd.DataFrame(
        dict(
            ratio=[0.10, 0.09, 0.10, 0.20, 0.50, 0.01],
            largest=[True, False, False, True, True, False],
            comparables=[4, 5, 10, 20, 21, 150],
            sales_rank=[1, 1, 1, 2, 2, 3],
        )
    )
    main, lead, cuts = proof_axes.condition(rows, "largest10", "top10")
    assert main.tolist() == [True, False, False, True, True, False]
    assert lead.tolist() == [False, True, True, True, True, True]
    assert cuts.tolist() == [0, 1, 1, 2, 3, 3]
    assert proof_axes.condition(rows, "s10", "top1")[1].tolist() == [
        False,
        False,
        True,
        False,
        False,
        False,
    ]
    assert proof_axes.condition(rows, "s50", "deep")[1].tolist() == [
        False,
        False,
        False,
        False,
        True,
        False,
    ]
    assert not proof_axes.condition(rows, "s05", "none")[1].any()
    assert len(proof_axes.definitions()) == len(set(proof_axes.definitions())) == 480


def test_annual_ties_use_nominal_position_and_unavailable_rows_stay_empty():
    values = np.full((3, 4, 2), -1.0, float)
    values[:, 0] = [[3.0, 2.0], [3.0, 1.0], [2.0, 0.0]]
    values[:, 2] = [[2.0, 0.0], [1.0, 1.0], [4.0, 2.0]]
    answer = annual.choose(values, np.array([9, 4, 2]), np.array([11, 15, 29]))
    assert answer.tolist() == [
        [3.0, 4.0, 15.0],
        [-1.0, -1.0, -1.0],
        [4.0, 2.0, 29.0],
        [-1.0, -1.0, -1.0],
    ]
    assert annual.MINIMUM.tolist() == [14, 27, 40, 54]


def test_carry_only_limits_new_signals_and_never_reorders_ties():
    order = np.array([[1, 0, 3, 2, 4], [0, 1, 2, 3, 4]])
    old = SimpleNamespace(
        signals=np.column_stack(([0, 0, 1, 1, 2], np.arange(5))),
        buy_args=(None, None, order, 3),
    )
    v = carry.window(old, 1, 2)
    assert v.buy_args[2].tolist() == [[3, 2], [2, 3]]
    assert v.signals is old.signals and v.buy_args[3] == 3
    assert old.buy_args[2].shape == (2, 5)

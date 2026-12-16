"""首年预热、月末决策、证据和开盘执行的最小独立样例。"""

import re
from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    company_claims as cc,
    consensus,
    denial,
    order_audit as audit,
    shares,
    smooth,
    smooth_review,
    template_transfer,
)


def test_month_changes_include_first_january_when_an_earlier_account_is_ready():
    d = np.array(
        [
            "20220104",
            "20220128",
            "20220207",
            "20220228",
            "20220331",
            "20220401",
            "20220630",
            "20220930",
            "20221230",
            "20230103",
            "20230131",
            "20230201",
        ]
    )
    # 交易日目录有缺口，只有新月份的第一天可以证明前一条是最后一个收盘。
    assert consensus.calendar(d, "每月", warmed=True).tolist() == [
        1,
        3,
        4,
        5,
        6,
        7,
        8,
        10,
    ]
    assert consensus.calendar(d, "每月").tolist() == [8, 10]
    assert consensus.calendar(d, "半年", warmed=True).tolist() == [6, 8]
    assert consensus.calendar(d, "每年", warmed=True).tolist() == [8]
    assert consensus.calendar(d, "每季", warmed=True).tolist() == [4, 6, 7, 8]


def test_monthly_decisions_never_take_the_last_incomplete_month_as_a_boundary():
    dates = np.array(
        pd.date_range("2022-01-01", "2026-12-04", freq="B").strftime("%Y%m%d")
    )
    dates = dates[~((dates >= "20220129") & (dates <= "20220206"))]
    points = consensus.calendar(dates, "每月", warmed=True)
    assert len(points) == 59
    assert dates[points[0]] == "20220128"
    assert dates[points[-1]] == "20261130"


def test_stitching_rolls_marked_equity_forward_but_never_counts_open_profit_as_a_win():
    base = [(np.array([[1.0, 1.3, 1.2]]), np.array([[0, 1, 1]]), np.array([[0, 1, 1]]))]
    late = [(np.array([[0.9, 1.1]]), np.array([[0, 1]]), np.array([[0, 1]]))]
    (q,) = smooth.stitching(base, late)
    assert np.allclose(q[0], [[1, 1.3, 1.2, 1.08, 1.32]])
    assert np.array_equal(q[1], [[0, 1, 1, 1, 2]])
    assert np.array_equal(q[2], [[0, 1, 1, 1, 2]])
    assert smooth_review.normalized(q, 1, 4)[0] == pytest.approx(
        np.log2(1.08) + 5 / 21 - 10 * (1 - 1.08 / 1.3)
    )


def test_smoothing_cannot_revive_an_inactive_strategy():
    s = smooth.regularize(np.array([[-1e8, 8.0, 2.0, 3.0]]), np.array([0, 0, 0, 1]))
    assert (s[:, 0] < -1e7).all()
    assert s[0].tolist() == [-1e8, 6.5, 3.5, 3.0]
    # 相同形态只取一条，平分时按规则号。
    assert smooth.picks(s[:1], np.array([1, 2, 2, 1])).tolist() == [[1, 3, -1, -1, -1]]
    assert smooth.picks(np.array([[1.0, 1.0, 1.0]]), np.array([1, 2, 3])).tolist() == [
        [0, 1, 2, -1, -1]
    ]


def test_template_scores_have_no_access_to_future_outcomes():
    h = np.array([[1.0, 1.05, 1.1, 0.4], [1.0, 1.1, 1.05, 99.0]])
    trade = np.array([[0, 1, 1, 2], [0, 1, 1, 2]])
    wins = np.array([[0, 1, 1, 1], [0, 1, 1, 2]])
    a = smooth.view([(h, trade, wins)] * 3, 3, 480)
    h[:, -1] = [499.0, 0.01]
    wins[:, -1] = [2, 1]
    assert np.allclose(a, smooth.view([(h, trade, wins)] * 3, 3, 480))
    assert a[0, 0] > a[0, 1]
    assert template_transfer.criteria([np.array([[3, 2, 1.5, 0.05]])] * 3).shape == (
        3,
        1,
    )


def test_independent_observer_does_not_see_today_sale():
    n = np.array([[1, 2, 3, 4, 5, 6, 7, 8, 9, 10]])
    w = np.array([[0, 0, 0, 1, 2, 2, 3, 4, 5, 6]])
    state = (np.ones_like(n), n, w)
    log = smooth_review.gates(state, 4, 3, 0, 4)
    assert log["observer_sales"] == 7 and log["recent_wins"] == 3
    assert not log["enabled"]
    assert smooth_review.gates(state, 4, 3, 0, 5)["enabled"]


def test_reallocate_only_idle_cash_and_only_after_todays_pnl():
    unit = np.array([[1.0, 1.0], [1.1, 1.0], [1.2, 1.0], [1.2, 1.3]])
    cash = np.array([True, False, True, False])
    budget, changes = shares.fractions(unit, cash, np.array([0, 1, 1, 1]), 0.5)
    assert changes == 1
    assert np.allclose(budget, [[0.5, 0.5], [0.55, 0.5], [0.55, 0.55], [0.55, 0.715]])
    fixed, _ = shares.fractions(unit, cash, np.zeros(len(unit)), 1 / 3)
    assert np.allclose(fixed.sum(axis=1), unit @ [1 / 3, 2 / 3])


def test_fixed_plan_removed_return_does_not_change_other_position():
    days = np.array(["1", "2", "3", "4", "5"])
    q = np.array([[1.0, 1.0], [1.1, 1.0], [1.25, 1.1], [1.25, 1.2], [1.5, 1.2]])
    skip = pd.DataFrame([dict(signal="1", entry="2", exit="3", slot=0)])
    assert np.allclose(shares.omit(q, days, skip), [1, 1, 1.05, 1.1, 1.2])


def test_denial_has_precedence_over_a_positive_looking_verb():
    terms = {"大飞机": {0}, "电视剧": {1}, "压铸": {2}}
    start = {term[0]: [term] for term in terms}
    lookup = (terms, start, re.compile("[大电压]"))
    s = "公司目前未有产品运用于大飞机。"
    assert cc.claims(s, lookup)[0][0] == 3
    assert denial.identify(s, "", lookup)[0][1] == "明确对象"
    assert cc.claims("公司主要产品已应用于大飞机。", lookup)[0][0] == 2
    denial_one = "公司未参与电视剧《作品甲》的拍摄。"
    assert cc.claims(denial_one, lookup)[1][0] == 1
    assert not denial.identify(denial_one, "", lookup)
    assert not denial.identify("公司目前没有相关计划。", "电视剧或压铸业务？", lookup)
    assert not denial.identify("感谢您的关注。", "公司主营大飞机吗？", lookup)
    assert (
        denial.identify("公司暂无相关产品。", "公司有压铸业务吗？", lookup)[2][1]
        == "单项泛指"
    )


def test_quote_boundary_and_listing_are_checked_on_both_days():
    assert audit.gap(10.01, 300) == 10.32
    assert audit.gap(10.5, 0) == 10.5
    code = "600001.SH"
    ds = np.array(pd.date_range("2026-01-01", periods=62, freq="B").strftime("%Y%m%d"))
    p = SimpleNamespace(
        codes=[code],
        days=ds,
        master=dict(
            stocks={code: ("主板", ds[0], "")},
            names={code: [(ds[61], "", "*ST示例"), (ds[0], ds[60], "示例")]},
        ),
    )
    assert not audit.eligibility(p, 59, 0)[2]
    assert audit.eligibility(p, 60, 0)[2]
    assert not audit.eligibility(p, 61, 0)[2]

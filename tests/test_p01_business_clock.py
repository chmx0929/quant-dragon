"""只用人造日期，按收盘重排和隔夜取消分别测试。"""

from types import SimpleNamespace as Box
import pandas as pd
import numpy as np
import pytest
from research.p01.business_grid.discovery import (
    company_claims as cc,
    event_checks as ec,
    lagged,
    manual,
    pool,
    regulatory,
    seam,
    strict,
    vesting,
)


def timeline():
    dates = ["20261126", "20261127", "20261130", "20261201", "20261202", "20261203"]
    arr = np.ones((len(dates), 3), bool)
    return Box(
        days=dates, valid=arr, available=arr.copy(), col={"a": 0, "b": 1, "c": 2}
    )


def test_visible_overnight_uses_declaration_not_publishing_clock_alone():
    day = "20261127"
    assert pool.visible(day, "2026-11-27 20:00:00") == day
    assert pool.visible(day, "2026-11-27 20:00:01") == "20261128"
    assert pool.visible(day, "2026-11-27 00:00:00") == "20261128"
    assert strict.morning(day, "2026-11-27 09:00:00") == day
    assert strict.morning(day, "2026-11-27 09:00:01") == "20261128"
    assert strict.morning(day, "2026-11-30 08:55:00") == "20261130"


def test_actual_open_enters_30_day_calendar_window_over_weekend():
    p = timeline()
    records = pd.DataFrame(
        [
            dict(ts_code="a", ann_date="20260501", float_date="20261230"),
            dict(ts_code="b", ann_date="20261128", float_date="20261230"),
            dict(ts_code="c", ann_date="20261202", float_date="20261214"),
        ]
    )
    after, before = strict.unlock_window(p, records, 0, 6)
    assert after[1].tolist() == [True, False, False]
    assert before[2].tolist() == [True, True, False]
    assert not before[4, 2] and before[5, 2]
    assert not after[2, 2]
    assert not after[-1].any()


def test_known_conditions_cancel_next_open_without_retroactive_ranking():
    p = timeline()
    records = pd.DataFrame(
        [
            dict(
                code="a",
                kind="条件",
                close_seen="20261129",
                open_seen="20261129",
                first="20261128",
                alternate="20261128",
                estimated=False,
            ),
            dict(
                code="b",
                kind="期限",
                close_seen="20260102",
                open_seen="20260102",
                first="20260901",
                alternate="20261114",
                estimated=False,
            ),
            dict(
                code="c",
                kind="期限",
                close_seen="20260102",
                open_seen="20260102",
                first="20261210",
                alternate="20261210",
                estimated=True,
            ),
        ]
    )
    closed, opened = ec.periods(p, records, both=True)
    assert closed[1].tolist() == [False, True, False]
    assert opened[2].tolist() == [True, True, False]
    assert not ec.periods(p, records, both=False)[1][2, 1]
    assert ec.periods(p, records, uncertain=True)[1][2, 2]


def test_disclosed_grant_and_registration_do_not_conflate_exercise_options():
    pages = [
        "公司首次授予日为2024年11月14日。",
        "限制性股票上市日期为2024年12月13日。首次解除限售期为自授予日起24个月后。",
    ]
    items = vesting.phases("20241212", pages)
    assert len(items) == 1 and items[0]["anchor"] == "20241114"
    assert items[0]["registration"] == "20241213" and items[0]["months"] == 24
    assert items[0]["period_page"] == 2 and not items[0]["estimated"]
    empty = vesting.phases("20241212", [])
    assert all(t["estimated"] for t in empty)
    assert vesting.date_plus("20240229", 12) == "20250228"


def test_close_only_matching_open_case_and_keep_unresolved():
    events = pd.DataFrame(
        [
            dict(
                code="a",
                party="公司",
                close_seen=d,
                disclosed=d,
                action=tag,
                numbers=case,
                progress=False,
                references="",
                key=d,
                title="证监会通知",
                url="",
            )
            for d, tag, case in [
                ("20260302", "开始", "11"),
                ("20260304", "开始", "22"),
                ("20260306", "结束", "22"),
            ]
        ]
    )
    q = regulatory.intervals(events, "close_seen", "20261201").set_index("start")
    assert q.loc["20260302", "end"] == ""
    assert q.loc["20260304", "end"] == "20260306"
    truncated = regulatory.intervals(events, "close_seen", "20260305")
    assert truncated.end.eq("").all()


def test_risk_authorities_do_not_confuse_advance_notice_with_decision():
    msg = ["公司收到中国证券监督管理委员会通知。"]
    assert (
        regulatory.decode("关于收到行政处罚事先告知书的公告", msg)["action"] != "结束"
    )
    assert (
        regulatory.decode("关于收到中国证监会行政处罚决定书的公告", msg)["action"]
        == "结束"
    )
    assert (
        regulatory.decode("关于收到行政处罚决定书的公告", ["市场监督管理局"])["action"]
        != "结束"
    )


def test_public_answer_requires_previous_day_and_respects_expiry():
    daily = np.array(["20261126", "20261127", "20261130", "20261201", "20271229"])
    k = 2 * 323 + 10
    data = pd.DataFrame(
        {
            "key": [
                (k - 1) * cc.MAGIC + 20261124,
                k * cc.MAGIC + 20261127,
                k * cc.MAGIC + 20261130,
            ],
            "status": [3, 2, 3],
        }
    )
    result = cc.lookup(data, daily, [2] * len(daily), [10] * len(daily), 365)
    assert result.tolist() == [0, 0, 2, 3, 0]


def test_group_labels_keep_highest_three_and_disallow_future_or_inactive():
    strength = np.array([[0.60, 0.59, 0.58, 0.51, 0.2, 0.9]] * 2)
    revenue = np.array([[0, 0, 0, 6, 7, 7]] * 2, np.int32)
    group, count = lagged.join(
        strength,
        strength,
        revenue,
        np.array([True] * 5 + [False]),
        np.array([True, False]),
    )
    assert group[0].tolist() == [2, 2, 2, 1, 1, 0]
    assert not group[1].any() and count.tolist() == [1, 1, 1, 1, 1, 0]


@pytest.mark.parametrize(
    "price,cap,buy,sell",
    [
        (10.30, 300, False, True),
        (10.29, 300, True, True),
        (11.0, 1100, False, True),
        (9.0, 0, True, False),
        (10.0, 0, False, True),
    ],
)
def test_open_is_executable_only_below_cap_and_non_limit_side(price, cap, buy, sell):
    p = Box(
        **{
            name: np.array([[v]])
            for name, v in dict(
                open=price,
                pre_close=10.0,
                ceiling=11.0,
                floor=9.0,
                valid=True,
                seasoned=True,
                halted=False,
                bounded=True,
            ).items()
        }
    )
    assert bool(manual.accepted(p, 0, 0, True, cap)) == buy
    assert bool(seam.allowed(p, 0, 0, cap)) == buy
    assert bool(manual.accepted(p, 0, 0, False)) == sell
    assert bool(seam.allowed(p, 0, 0)) == sell
    p.valid[0, 0] = False
    assert not manual.accepted(p, 0, 0, True, cap)
    assert bool(manual.accepted(p, 0, 0, False)) == sell

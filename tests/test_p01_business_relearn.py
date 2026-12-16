"""完整预热、增补公告风险与条件参数重放的边界。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from research.p01.business_grid.discovery import (
    balance_focus as bf,
    bank,
    catalog_source as cs,
    catalog_speed as fast,
    issue_radar as ir,
    market_grid as mg,
    rank_focus as rf,
    regulatory as law,
    relearn as rl,
    release_source as rs,
    risk_channels as ch,
    smooth,
)


def test_grade_statistics_look_only_at_prior_eligible_trades():
    n = 12
    scores = np.ones((2, n, 4), float)
    scores[:, :, 0] = 4
    scores[:, :, 1] = 2
    scores[:, :, 3] = 0
    scores[:, :, 2] = 1.0
    scores[1, [0, 1, 2], 2] = 2.0
    groups = np.array(list("SSSSCCCCRRRR"))
    v = rl.precise(scores, groups)
    assert (
        v["second"] and v["share"] == 0.625 and v["positive"] == 0.25 and not v["full"]
    )
    scores[1, 2, 0] = 3
    u = rl.precise(scores, groups)
    assert u["S"] == 3 and u["S_twice"] == 5 and u["positive"] == pytest.approx(2 / 9)
    assert not u["full"]


def test_no_eligible_members_never_buys_at_full_size():
    grades = np.zeros((2, 4, 4))
    q = rl.precise(grades, np.array(list("SRCC")))
    assert not q["second"] and not q["full"] and np.isnan(q["positive"])
    grades[:, :, 0] = 4
    grades[:, :, 1] = 3
    grades[:, :, 2] = 2
    q = rl.precise(grades, np.array(list("SRCC")))
    assert not q["second"] and q["full"] and q["share"] == 0.5


def test_historical_signal_is_unchanged_by_future_switch():
    dates = np.array(["20210429", "20210430", "20210506"])
    ids = list(dict.fromkeys(bf.LOW + (bf.TARGET,) + rf.WATCH))
    policy = pd.DataFrame(dict(plan=ids, group=np.arange(len(ids)), gate=0))
    order = np.stack([np.tile([[k], [k + 50]], (1, 3)) for k in range(len(ids))])
    flags = np.ones((1, 100, 3), bool)
    x = pd.DataFrame(
        dict(update=["20210429", "20210430"], second=[False, True], full=[False, True])
    )
    a, ratios = rl.choose(policy, order, flags, dates, x)
    assert a[0, 0] == ids.index("r1104") and a[0, 1] == ids.index(bf.TARGET) + 50
    assert ratios.tolist() == [False, True, True]
    z, _ = rl.choose(policy, order[:, :, :1], flags[:, :, :1], dates[:1], x.iloc[:1])
    assert np.array_equal(z, a[:, :1])
    flags[0, a[0, 1], 1] = False
    b, _ = rl.choose(policy, order, flags, dates, x)
    assert b[0, 1] == -1


def test_release_filter_never_opens_with_missing_date():
    frame = pd.DataFrame(
        {
            "title": [
                "股东限售股份解禁上市的公告",
                "解除限售股份上市流通的提示性公告",
                "关于解除限售的核查意见",
                "限制性股票解除限售条件成就的公告",
                "股东大会会议资料",
                None,
            ]
        }
    )
    assert rs.check(frame).index.tolist() == [0, 1]


def test_new_case_is_not_backdated_and_old_decision_is_not_erased():
    pages = ["中国证券监督管理委员会决定对本公司违法行为调查。"]
    title = "关于收到行政处罚事先告知书的公告"
    base = law.decode(title, pages)
    assert base["action"] == "其他"
    extra = ir.extended(title, pages, base)
    assert extra["action"] == "开始" and extra["progress"]
    assert ir.extended(title, [], base)["action"] == "其他"
    for title in (
        "关于公司尚未收到行政处罚事先告知书的提示性公告",
        "对行政处罚事先告知书的核查意见",
    ):
        q = law.decode(title, pages)
        assert ir.extended(title, pages, q)["action"] == "其他"
    assert ir.embargo("20220506", "20220506") == "20220507"
    assert ir.embargo("20220506", "20220508") == "20220508"


def test_unlock_uses_entry_day_window_and_morning_only_cancel():
    p = SimpleNamespace(
        days=[
            "20220303",
            "20220304",
            "20220307",
            "20220308",
            "20220406",
            "20220407",
            "20220408",
        ],
        col={"A": 0, "B": 1},
        codes=["A", "B"],
    )
    q = pd.DataFrame(
        dict(
            code=["A", "B"],
            open_seen=["20220307", "20220101"],
            close_seen=["20220307", "20220101"],
            origin=["上市", "登记"],
            due=["20220406", "20220406"],
        )
    )
    after, before = ir.windows(p, q, ir.Risk("date", ir.EXPLICIT, 0))
    assert before[:, 0].tolist() == [False, False, True, True, True, False, False]
    assert after[:, 0].tolist() == [False, False, True, True, True, False, False]
    assert after[:, 1].tolist() == [False, True, True, True, True, False, False]
    after, before = ir.windows(p, q, ir.Risk("post", ("登记",), 1))
    assert not after[:, 0].any() and before[5, 1] and not before[6, 1]
    flags = ir.case_flags(
        p, pd.DataFrame(dict(code=["A"], start=["20220304"], end=["20220308"]))
    )
    assert flags[:, 0].tolist() == [False, True, True, False, False, False, False]


def test_same_vote_rules_are_decided_at_signal():
    def vote(second):
        return pd.DataFrame(
            dict(
                update=["20221230", "20230131", "20230228"],
                through=["20221230", "20230131", "20230228"],
                second=second,
                share=np.where(second, 0.6, 0.4),
                first_good=0.25,
                second_good=0.6,
                average=0.0,
                median=0.0,
                full=second,
            )
        )

    one = vote([True, True, False])
    two = vote([True, False, False])
    q = list(ch.merge(one, two))
    assert q[2].second.tolist() == [True, False, False]
    assert q[3].second.tolist() == [True, True, False]
    assert q[3].full.tolist() == [True, True, False]
    two.loc[1, "through"] = "20230202"
    with pytest.raises(ValueError):
        list(ch.merge(one, two))


def test_daily_market_masks_cannot_see_the_next_session():
    series = np.array([50, 48, 45, 65, 70, 42, 55])
    count = np.array([80, 78, 110, 82, 61, 73, 82])
    full = list(mg.masks(series, count))
    prefix = list(mg.masks(series[:5], count[:5]))
    assert (
        len(full)
        == 1 + len(mg.SCORE) * len(mg.COUNT) + len(mg.SCORE) + len(mg.COUNT) + 5
    )
    for x, y in zip(full, prefix, strict=True):
        assert np.array_equal(x[-1][:5], y[-1])
    assert full[0][-1].tolist() == [True, False, False, True, False, False, True]
    assert full[-5][-1].tolist() == [False, True, False, False, True, False, False]


def test_technical_menu_does_not_fill_blank_plan_and_obeys_cap():
    market = np.array([[True, True, False, True]])
    picks = np.full((3, 4, 1, 4), -1, np.int16)
    picks[:, 0, 0, :] = [0, 0, 0, -1]
    status = np.zeros((3, 4, 2), np.int32)
    status[:, :, -1] = -1
    levels = np.zeros_like(status)
    levels[:, 1, 0] = 2
    x = SimpleNamespace(
        picks=picks,
        market=market,
        days=np.arange(4),
        status=status,
        levels=levels,
        sold=np.array([[3]], np.int16),
    )
    book = pd.DataFrame(
        dict(mode=["priority"], entry=[0], market=[0], cap=[1], sell=[0])
    )
    for proposed, sold in cs.plans(x, book):
        assert proposed.tolist() == [[0, 0, -1, -1]]
        assert sold.tolist() == [[3, -1, -1, -1]]


def test_batch_stats_match_direct_and_ignore_future():
    rng = np.random.default_rng(116)
    nav = np.cumprod(1 + rng.normal(0, 0.02, (7, 92)), axis=1)
    count = np.arange(92)[None, :] + np.zeros((7, 92), int)
    won = count // 2
    ends = np.array([7, 20, 41, 55])
    widths = np.array([5, 8, 50, 90])
    x = fast.summaries(nav, count, won, ends, widths)
    for u, w in enumerate(widths):
        for t, end in enumerate(ends):
            q = bank.observe(nav, count, won, max(0, end - w), end)
            np.testing.assert_array_equal(x[u, t], q)
    nav[:, 55:] *= 100
    assert np.array_equal(fast.summaries(nav, count, won, ends, widths), x)
    labels = np.array([1, 1, 0, 0, 1, 3, 5])
    values = rng.normal(size=(3, 7))
    values[:, 0] = -1e8
    assert np.array_equal(
        fast.regularize(values, labels), smooth.regularize(values, labels)
    )

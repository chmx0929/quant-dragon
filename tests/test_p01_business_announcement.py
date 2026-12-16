"""通过逐日截断、并行风险和交易时钟测试公告层。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest
from research.p01.business_grid.discovery import (
    announced_input as a,
    announced_replay as rev,
    market_split as mk,
    release_dates as rd,
)


def sample():
    x = dict(
        code="600000.SH",
        key="issue",
        origin="登记",
        kind="再融资",
        disclosed="20220901",
        open_seen="20220902",
        close_seen="20220902",
        due="20230301",
    )
    y = dict(
        code=x["code"],
        key="notice",
        kind=x["kind"],
        disclosed="20230227",
        open_seen="20230228",
        close_seen="20230228",
        due="20230301",
        strong="True",
        past="False",
        relevant="True",
        method="文字",
    )
    panel = SimpleNamespace(
        days=pd.bdate_range("20230123", "20230509").strftime("%Y%m%d").tolist(),
        codes=[x["code"], "b"],
        col={x["code"]: 0, "b": 1},
    )
    return x, y, panel


def test_prior_release_no_reallocation_and_boundaries():
    x, y, p = sample()
    q = a.periods(pd.DataFrame([x]), pd.DataFrame([y]), a.RULES[5])
    assert q.close_last.iat[0] == "20230301" and q.close_proof.iat[0] == y["key"]
    close, open_ = a.flags(p, q)
    assert np.array_equal(
        np.array(p.days)[close[:, 0]][[0, -1]], ["20230127", "20230301"]
    )
    assert np.array_equal(
        np.array(p.days)[open_[:, 0]][[0, -1]], ["20230130", "20230301"]
    )
    assert not open_[:, 1].any()
    y["open_seen"] = "20230301"
    y["close_seen"] = "20230302"
    c, m = a.flags(p, a.official(pd.DataFrame([y])))
    assert not c.any() and m[:, 0].sum() == 1 and m[p.days.index("20230301"), 0]


@pytest.mark.parametrize(
    "field,val",
    [
        ("kind", "不确定"),
        ("kind", "首发"),
        ("kind", "股权激励"),
        ("key", "issue"),
        ("due", "20230303"),
        ("code", "b"),
        ("disclosed", "20220831"),
    ],
)
def test_no_wrong_match(field, val):
    x, y, p = sample()
    y[field] = val
    q = a.periods(pd.DataFrame([x]), pd.DataFrame([y]), a.RULES[5])
    assert q.close_last.iat[0] == "20230430" and q.close_proof.iat[0] == ""


def test_only_visible_confirmation_can_change_future():
    x, y, p = sample()
    y.update(open_seen="20230308", close_seen="20230309")
    q = pd.DataFrame([x])
    v = pd.DataFrame([y])
    active = a.periods(q, v, a.RULES[5])
    assert active.open_last.iat[0] == "20230307"
    assert active.close_last.iat[0] == "20230308"
    c, m = a.flags(p, active)
    for d in (
        "20230228",
        "20230301",
        "20230306",
        "20230307",
        "20230308",
        "20230309",
        "20230404",
    ):
        i = p.days.index(d)
        for field, full, j in (("close_seen", c, 0), ("open_seen", m, 1)):
            seen = a.periods(q, v[v[field] <= d], a.RULES[5])
            assert np.array_equal(a.flags(p, seen)[j][: i + 1], full[: i + 1])


def test_risk_overlaps_and_no_match_when_delayed():
    x, y, p = sample()
    y["due"] = "20230304"
    q = pd.DataFrame([x, dict(x, due="20230320", key="2")])
    z = a.periods(q, pd.DataFrame([y]), a.RULES[7])
    assert z.close_last.tolist() == ["20230304", "20230519"]
    ca, ma = a.flags(p, z)
    assert ca[-1, 0] and ma[-1, 0]
    for j, m in enumerate([ca, ma]):
        assert np.array_equal(
            m, np.logical_or.reduce([a.flags(p, z.iloc[[k]])[j] for k in range(len(z))])
        )


def test_ignore_retraction_and_missing_evidence():
    _, y, p = sample()
    v = pd.DataFrame(
        [
            dict(y, future_tag="True"),
            dict(y, method="文字", strong="False", key="2"),
            dict(y, strong="False", method="无正文", key="3"),
            dict(y, key="4", past="True"),
        ]
    )
    assert a.formal_records(v).key.tolist() == ["notice"]
    assert a.formal_records(v, True).key.tolist() == ["notice", "2"]
    c, m = a.flags(p, a.official(v.iloc[:0]))
    assert not c.any() and not m.any()
    v.loc[0, "close_seen"] = y["disclosed"]
    with pytest.raises(ValueError):
        a.formal_records(v)


def test_releases_exact_or_review():
    x = rd.timeline(
        ["股权登记日为2023年2月22日。本次限售股上市流通日期为2023年3月1日。"],
        "20230221",
    )
    assert [r["due"] for r in x] == ["20230301"]
    assert rd.category("股权分置改革解除限售上市流通提示") == "股改"
    assert rd.category("关于公司首次公开发行股票上市流通") == "首发"


def test_changes_are_on_the_correct_signal_and_open():
    _, _, p = sample()
    days = np.array(p.days[-3:])
    mask = np.zeros((len(p.days), 2), bool)
    mask[-2, 0] = True
    old = (np.array([[0, 0, -1]]), np.array([[2, 3, -1]]))
    new = (np.array([[0, 1, 1]]), np.array([[-1, 3, -1]]))
    z = rev.differences(p, days, old, new, (mask, mask))
    assert z.denied.tolist() == [True, False, False]
    assert z.dropped.tolist() == [False, True, False]
    assert z.new.tolist() == [p.codes[0], "b", "b"] and z.old.iloc[-1] == ""


def test_decomposition_interaction():
    z = mk.TESTS.astype(float)
    parts = np.stack(
        [3 * z[:, 0] * z[:, 2] + 2 * z[:, 1], 5 * z[:, 4] - z[:, 3]], axis=-1
    )
    assert np.allclose(
        mk.contribution(parts), [[1.5, 0], [2, 0], [1.5, 0], [0, -1], [0, 5]]
    )

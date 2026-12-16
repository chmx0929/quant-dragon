"""公告时点、原始归属和再融资锁定月数的正反例。"""

from types import SimpleNamespace
import numpy as np
import pandas as pd
import pytest

from research.p01.business_grid.discovery import (
    event_checks,
    filing_verify as fv,
    issue_extra as extra,
    issue_terms as terms,
    issue_validate as validate,
    issuer_titles,
    strict,
)


@pytest.mark.parametrize(
    "raw,months",
    [
        ("六", 6),
        ("十", 10),
        ("十八", 18),
        ("三十六", 36),
        ("六十", 60),
        ("十二", 12),
        ("24", 24),
        ("十十", -1),
        ("二一", -1),
    ],
)
def test_calendar_months_are_not_annualized(raw, months):
    assert terms.as_months(raw) == months


@pytest.mark.parametrize(
    "title,category",
    [
        ("关于发行股份购买资产之新增股份上市公告书", "重组"),
        ("公司首次公开发行股票并上市公告书", "首发"),
        ("非公开发行股票发行情况报告书", "再融资"),
        ("关于参股公司首次公开发行股份上市的公告", "排除"),
        ("子公司发行结果公告", "排除"),
        ("关于控股股东延长股份锁定期的公告", "延长"),
        ("解除限售股份上市流通的公告", "流通"),
        ("关于非公开发行股份之法律意见书", "排除"),
        ("关于公司可转债上市公告书", "排除"),
    ],
)
def test_title_category_avoids_subsidiary_and_legal_opinions(title, category):
    assert terms.category(title) == category


def test_previously_declared_lock_not_extended_by_unmet_conditions():
    body = "新增股份上市日期为2021年12月31日。认购对象自股份上市之日起十八个月内不转让。股价低于发行价，锁定期自动延长6个月。"
    a = terms.parse([body], "再融资", "20211223", "")
    assert len(a) == 1 and a[0]["months"] == 18 and a[0]["due"] == "20230630"
    assert a[0]["start"] == "20211231" and not a[0]["estimated"]
    assert not terms.parse(["有关部门审核通过后12个月。"], "重组", "20211223", "")


def test_exact_release_and_extension_not_recomputed_from_old_period():
    a = terms.parse(
        ["公司本次限售股份可上市流通日期：2022年1月17日。原股份锁定期为12个月。"],
        "流通",
        "20220110",
        "",
    )
    assert [u["due"] for u in a] == ["20220117"] and a[0]["origin"] == "明示"
    b = terms.parse(["其他股东锁定期延长至2023年5月28日。"], "延长", "20230201", "")
    assert b[0]["due"] == "20230528" and b[0]["months"] == 0
    assert not terms.parse(
        ["限售股可上市流通日期：2023年2月30日。"], "流通", "20230201", ""
    )


def test_unknown_registration_has_explicit_flag():
    a = terms.parse(["本次新增股份锁定期为六个月。"], "重组", "20230217", "")
    assert a[0]["origin"] == "披露日近似" and a[0]["estimated"]


def test_first_listing_stamp_cannot_be_visible_early(monkeypatch):
    monkeypatch.setattr(
        terms.optical, "text", lambda row: (["新增股份锁定期为36个月。"], "文字")
    )
    row = SimpleNamespace(
        ts_code="600000.SH",
        ann_date="20210102",
        rec_time="2021-01-02 13:00:00",
        title="首次公开发行股票上市公告书",
        key="4",
        url="http://example.org/4",
    )
    a, mark = terms.process(row, "20210107")
    assert mark["rows"] == 1
    assert a[0]["close_seen"] == a[0]["open_seen"] == "20210107"
    assert a[0]["due"] == "20240107"


def test_extra_titles_use_canonical_urls_and_real_subjects():
    q = pd.DataFrame(
        dict(
            title=[
                "本次非公开发行股票发行情况报告书",
                "股份锁定期延长公告",
                "关于子公司发行情况报告书",
                "关于公司收到行政处罚事先告知书的公告",
                "关于限制性股票解除限售条件成就的公告",
            ],
            url=["http://x/1", "http://x/2", "http://x/3", "http://x/4", "http://x/5"],
        )
    )
    x = extra.extra_patterns(q, {"https://x/2"}, set(), {"https://x/5"})
    assert x.index.tolist() == [0, 3]
    assert x.purpose.tolist() == ["issued", "case"]
    assert issuer_titles.END == "20261204"


def test_checked_text_uses_matching_hash_and_retains_image_flag(monkeypatch):
    q = pd.DataFrame([dict(key="1", sha="", path="absent.pdf", error="missing")])
    monkeypatch.setattr(validate.optical, "text", lambda r: ([], "无正文"))
    a = validate.verify(q)
    assert (
        not a.trusted.iat[0]
        and a.method.iat[0] == "无正文"
        and a.capture_error.iat[0] == "missing"
    )


def test_report_short_title_is_limited_to_proven_filing():
    x = SimpleNamespace(
        ann_date="20220428",
        ts_code="601225.SH",
        title="年报全文",
        url="http://static.cninfo.com.cn/finalpage/2022-04-28/1213161683.PDF",
    )
    assert fv.article(x.ts_code, "20211231", x.ann_date, x)["url"].startswith("https:")
    assert fv.article(x.ts_code, "20211231", "20220429", x) is None
    x.ts_code = "601000.SH"
    assert fv.article(x.ts_code, "20211231", x.ann_date, x) is None
    assert not fv.full(["2021年年度报告摘要601225"] * 32, "601225.SH", "20211231")


def test_announcement_does_not_trigger_ranking_before_receipt():
    days = ["20230103", "20230104", "20230105", "20230106", "20230109"]
    p = SimpleNamespace(
        days=days, col={"x": 0}, available=np.ones((len(days), 1), bool)
    )
    q = pd.DataFrame(
        [
            dict(
                code="x",
                kind="期限",
                close_seen="20230106",
                open_seen="20230106",
                first="20230204",
                alternate="20230204",
                estimated=False,
            )
        ]
    )
    after, pre = event_checks.periods(p, q, days=0)
    assert after[:, 0].tolist() == [False, False, False, True, True]
    assert pre[:, 0].tolist() == [False, False, False, True, True]
    q["estimated"] = True
    assert not event_checks.periods(p, q, days=0)[0].any()
    assert strict.morning("20230105", "2023-01-05 00:00:00") == "20230106"
    assert strict.morning("20230105", "2023-01-05 09:00:01") == "20230106"
    assert strict.morning("20230105", "2023-01-05 09:00:00") == "20230105"

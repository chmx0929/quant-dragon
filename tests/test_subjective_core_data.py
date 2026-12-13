"""核心票研究原始价、复权和开盘可交易日历。"""

from types import SimpleNamespace

import numpy as np
import pytest

from research.subjective import core_data as prices


def test_eligibility_by_date_with_st_and_delisting():
    records = {
        "stocks": {
            "000001.SZ": ("主板", "20240102", "20240105"),
            "300001.SZ": ("创业板", "20240101", ""),
            "600001.SH": ("主板", "20240106", ""),
        },
        "names": {
            "000001.SZ": [
                ("20240104", "", "普通"),
                ("20240103", "20240103", "*ST测试"),
                ("20240102", "20240102", "普通"),
            ]
        },
    }
    codes, valid = prices.universe(records, [f"2024010{n}" for n in range(1, 6)])
    assert codes == ["000001.SZ"]
    assert valid[:, 0].tolist() == [False, True, False, True, False]


@pytest.mark.parametrize(
    "px,factor,valid,halted,upper,lower,buy,sell,bounded",
    [
        (10, 2, True, False, 11, 9, True, True, True),
        (10, 2, False, False, 11, 9, False, True, True),
        (10, 2, True, True, 11, 9, False, False, True),
        (11, 2, True, False, 11, 9, False, True, True),
        (9, 2, True, False, 11, 9, True, False, True),
        (12, 2, True, False, 11, 9, False, False, True),
        (10, np.nan, True, False, 11, 9, False, False, True),
        (np.nan, 2, True, False, 11, 9, False, False, True),
        (10, 2, True, False, np.nan, np.nan, False, False, False),
        (10, 2, True, False, 999999.999, 0.01, False, False, False),
        (10, 2, True, False, 99999.999, 0.01, False, False, False),
        (10, 2, True, False, 10.125, 9.875, True, True, True),
    ],
)
def test_opening_never_uses_close_or_total_volume(
    px, factor, valid, halted, upper, lower, buy, sell, bounded
):
    result = prices.opening(
        *(np.array([x]) for x in (px, factor, valid, halted, upper, lower))
    )
    assert {k: bool(v[0]) for k, v in result.items()} == dict(
        buy=buy, sell=sell, bounded=bounded
    )


def test_pre_close_after_split_and_same_anchor_across_qfq_prices():
    a = {
        "close": np.array([[12.0], [6.3]]),
        "open": np.array([[12.0], [6.0]]),
        "high": np.array([[12.0], [6.5]]),
        "pre_close": np.array([[11.0], [6.0]]),
        "factor": np.array([[1.0], [2.0]]),
    }
    assert prices.ex_date_check(a) == dict(
        factor_changes=1, over_one_cent=0, max_yuan=0
    )
    d1, d2 = "20220104", "20220105"
    code = "000001.SZ"

    def source(first_high):
        return SimpleNamespace(
            read=lambda _: {
                d1: {code: {"open": 6.0, "high": first_high, "close": 6.0}},
                d2: {code: {"open": 6.0, "high": 6.5, "close": 6.3}},
            }
        )

    assert prices.qfq_check(source(6.0), a, [d1, d2], [code], 0)["observations"] == 6
    with pytest.raises(ValueError, match="前复权比例"):
        prices.qfq_check(source(12.0), a, [d1, d2], [code], 0)


def test_missing_official_bands_reported_separately_from_sentinels():
    upper = np.array([[np.nan, 99999.999, 10.125]])
    lower = np.array([[np.nan, 0.01, 9.875]])
    halted = np.zeros((1, 3), dtype=bool)
    a = dict(
        codes=["A", "B", "C"],
        open=np.full((1, 3), 10.0),
        factor=np.ones((1, 3)),
        valid=~halted,
        up=halted,
    )
    a.update(prices.opening(a["open"], a["factor"], a["valid"], halted, upper, lower))
    report = prices.coverage(a, 0, halted, upper, lower)
    assert report["missing_bound_codes"] == ["A"]
    assert report["missing_official_bounds"] == report["no_regular_limit"] == 1
    assert report["non_cent_limits"] == report["missing_or_unrestricted_bounds"] == 2
    assert report["buy_stock_days"] == report["sell_stock_days"] == 1


def test_download_rejects_wrong_code_day_or_duplicate():
    d, code = "20220104", "000001.SZ"

    def fetch(*records):
        class Frame(tuple):
            def itertuples(self):
                return iter(self)

        return prices.download_bounds(
            SimpleNamespace(stk_limit=lambda **_: Frame(records)), code, {d}
        )

    row = SimpleNamespace(ts_code=code, trade_date=d, up_limit=11.0, down_limit=9.0)
    assert fetch(row) == {d: [11.0, 9.0]}
    with pytest.raises(ValueError):
        fetch(row, row)
    row.trade_date = "20270101"
    with pytest.raises(ValueError):
        fetch(row)
    row.trade_date, row.ts_code = d, "600000.SH"
    with pytest.raises(ValueError):
        fetch(row)

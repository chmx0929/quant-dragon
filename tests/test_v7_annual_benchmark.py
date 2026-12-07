import pytest

from scripts.v7_annual_benchmark import benchmark_returns


def test_index_uses_nav_boundaries_and_carries_december_close():
    days = ["20221229", "20221230", "20230103"]
    index = {day: {"close": value} for day, value in [
        ("20211201", 50), (days[0], 100), (days[1], 110), (days[2], 99), ("20230104", 120)]}
    annual, total, ends = benchmark_returns(days, index)
    assert annual == pytest.approx({"2022": 10, "2023": -10})
    assert total == pytest.approx(-1)
    assert ends == {"2022": "20221230", "2023": "20230103"}
    del index["20230103"]
    with pytest.raises(ValueError, match="20230103"):
        benchmark_returns(days, index)

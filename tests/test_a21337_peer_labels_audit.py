"""只用合成样本测试行业配对对照，无需本机行情。"""

import pytest

from research.a21337.audit_peer_labels import pair_rates


def test_matched_industries_and_multiple_labels():
    # 同组的 AA 一对、AB 两对。异组 AA 命中 1/2，AB 命中 1/1。
    rows = [
        ("A", "w", ["x", "y"]),
        ("A", "w", ["y", "z"]),
        ("B", "w", ["x"]),
        ("A", "v", ["x"]),
        ("A", "w", []),
        ("", "v", ["x"]),
    ]
    stocks = {i: dict(industry=a, group=g, tag=k) for i, (a, g, k) in enumerate(rows)}
    result = pair_rates(stocks, "tag")
    assert result["matched_pairs"] == 3
    assert result["shared"] == 2
    assert result["peer_rate"] == pytest.approx(2 / 3)
    assert result["control_rate"] == pytest.approx(5 / 6)


def test_no_control_is_unknown_and_etf_names_are_atomic():
    stocks = {
        1: dict(industry="A", group="w", etf="电池ETF"),
        2: dict(industry="A", group="w", etf="电力ETF"),
    }
    result = pair_rates(stocks, "etf")
    assert result["unmatched_pairs"] == 1
    assert result["peer_rate"] is None and result["control_rate"] is None
    stocks[3] = dict(industry="A", group="v", etf="电池ETF")
    result = pair_rates(stocks, "etf")
    assert result["peer_rate"] == 0 and result["control_rate"] == 0.5

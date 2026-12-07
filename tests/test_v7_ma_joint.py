import numpy as np

from research.rebuild.v7_ma_joint import account_scores, encode_orders, endpoint_terms, profile


def test_year_marks_pending_and_same_open_rotation():
    days = ["20241230", "20241231", "20250102", "20251231", "20261204"]
    orders = [["20241230", "A"], ["20241231", "B"], ["20250102", "C"]]
    lots = {
        ("20241230", "A"): dict(d="20241230", c="A", entry_px=100, exit_px=120,
                                x="20250102", exit_signal_date="20241231"),
        ("20250102", "C"): dict(d="20250102", c="C", entry_px=40),
    }
    marks = {"20241230": {"A": {"close": 110}}, "20241231": {},
             "20250102": {"C": {"close": 40}}, "20251231": {"C": {"close": 42}},
             "20261204": {"C": {"close": 43}}}
    ids, matrix, alias = encode_orders({"one": orders, "same": orders}, days)
    fee = 0.4
    result = profile(account_scores(matrix, *endpoint_terms(ids, lots, days, marks, fee))[0])
    assert alias == [["one", "same"]]
    assert result["train"]["n"] == 0
    assert np.isclose(1 + result["train"]["net"] / 100, 1.1*np.sqrt(1-fee/100))
    assert result["2025"]["n"] == result["2025"]["wins"] == 1
    assert result["2026"]["n"] == 0
    assert np.isclose(result["2026"]["net"], 100*(43/42-1))
    assert np.isclose(result["full"]["net"], 100*(1.2*(43/40)*(1-fee/100)**1.5-1))

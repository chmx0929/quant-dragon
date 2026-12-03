# -*- coding: utf-8 -*-
"""条件回测的验证器与槽位模拟单测（2026-11-14）。"""
import numpy as np
import pytest

from scripts.backtest_conditions import (DEFAULTS, compute_signals, metrics,
                                         simulate, validate)


def _panel(n_days=30):
    dates = [f"202501{d:02d}" for d in range(1, n_days + 1)]
    codes = ["600000.SH", "600001.SH"]
    close = np.array([[10.0 + i * 0.1, 20.0 - i * 0.02] for i in range(n_days)], dtype=np.float32)
    return {
        "dates": dates, "codes": codes,
        "open": close.copy(), "close": close,
        "pct": np.zeros((n_days, 2), dtype=np.float32),
        "amount": np.full((n_days, 2), 500000.0, dtype=np.float32),
        "turnover": np.full((n_days, 2), 5.0, dtype=np.float32),
        "circ_mv": np.full((n_days, 2), 500000.0, dtype=np.float32),
    }


def _loose():
    return {"min_amount_yi": 0, "min_turnover": 0, "min_circ_mv_yi": 0,
            "min_vol_ratio": 0, "max_mom20": 100, "min_dist_ma20": -100,
            "top_n": 2, "hold_days": 1}


def test_validate_defaults_and_dates():
    panel = _panel()
    p = validate({"start": panel["dates"][0], "end": panel["dates"][-1]}, panel["dates"])
    assert p["top_n"] == DEFAULTS["top_n"]
    assert p["_start_idx"] == 0
    assert p["_end_idx"] == len(panel["dates"]) - 1


def test_validate_rejects_bad_input():
    dates = _panel()["dates"]
    with pytest.raises(ValueError):
        validate({"start": "2025-01-01"}, dates)
    with pytest.raises(ValueError):
        validate({"rank_by": "magic"}, dates)
    with pytest.raises(ValueError):
        validate({"top_n": 99}, dates)
    with pytest.raises(ValueError):
        validate({"start": "20260101", "end": "20250101"}, dates)


def test_signals_and_slots():
    panel = _panel()
    p = validate(_loose(), panel["dates"])
    signals, counts, _, details = compute_signals(panel, p, [], {}, detail_idx=len(panel["dates"]) - 1)
    assert counts.max() >= 1
    assert any(signals)
    assert details and {"ts_code", "rank", "vol_ratio"} <= set(details[0])
    sim = simulate(panel, signals, p)
    assert sim["curve"]
    assert sim["curve"][-1]["equity"] > 0
    assert sim["trades"], "应产生交易"
    met = metrics(sim["curve"], sim["trades"], p, sim["exposure_pct"])
    assert met["n_trades"] == len(sim["trades"])
    assert "total_return_pct" in met

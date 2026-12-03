# -*- coding: utf-8 -*-
"""信号回测（KDJ/MACD + 量能）的指标与参数单测。"""
import numpy as np
import pytest

import scripts.backtest_signal_strategy as S


def _panel(n_days=120):
    rng = np.random.default_rng(7)
    close = np.cumprod(1 + rng.normal(0, 0.01, (n_days, 3)), axis=0).astype(np.float32) * 10
    dates = [f"2024{(i // 28) + 1:02d}{(i % 28) + 1:02d}" for i in range(n_days)]
    return {
        "dates": dates, "codes": ["600000.SH", "600001.SH", "600002.SH"],
        "open": close.copy(), "high": (close * 1.01).astype(np.float32),
        "low": (close * 0.99).astype(np.float32), "close": close,
        "pct": np.zeros((n_days, 3), dtype=np.float32),
        "amount": np.full((n_days, 3), 500000.0, dtype=np.float32),
        "turnover": np.full((n_days, 3), 5.0, dtype=np.float32),
        "circ_mv": np.full((n_days, 3), 500000.0, dtype=np.float32),
    }


def test_indicators_shapes():
    p = _panel()
    ind = S.compute_indicators(p)
    assert ind["volume"].shape == (120, 3)
    assert ind["kdj_cross"].shape == (120, 3)
    assert ind["macd_cross"].shape == (120, 3)
    assert np.isfinite(ind["volume"]).any()


def test_validate_signal_params():
    p = _panel()
    dates = p["dates"]
    out = S.validate({"start": dates[60], "end": dates[-1], "resonance": "any",
                      "top_n": 3, "hold_days": 2, "cross_window": 2}, dates, set(dates))
    assert out["resonance"] == "any"
    assert out["hold_days"] == 2
    with pytest.raises(ValueError):
        S.validate({"resonance": "magic"}, dates, set(dates))
    with pytest.raises(ValueError):
        S.validate({"cross_window": 99}, dates, set(dates))


def test_augment_trades_benchmark():
    trades = [{"entry_date": "20240102", "exit_date": "20240104", "net_pct": 2.0}]
    out, excess = S.augment_trades(trades, {"20240102": 100.0, "20240104": 101.0})
    assert out[0]["benchmark_pct"] == 1.0
    assert out[0]["excess_pct"] == 1.0
    assert excess[0] == pytest.approx(1.0)

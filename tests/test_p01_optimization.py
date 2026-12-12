"""P01 预注册试验。用合成数据校验边界、时间顺序、扣费和判据。"""
import json

import numpy as np
import pytest

from research.rebuild import p01_optimization as opt
from research.rebuild.topdown_v9 import upper_quartile_close


@pytest.mark.parametrize(("high", "low", "close", "expected"), [
    (10.4, 10.0, 10.3, True), (10.4, 10.0, 10.2999, False),
    (10.4, 10.0, 10.4, True), (10, 10, 10, False), (9, 10, 10, False),
    (11, 10, 11.01, False), (11, 10, 9, False), (11, 0, 11, False),
    (None, 10, 11, False), (11, np.nan, 11, False), (11, 10, np.inf, False),
])
def test_signal_close_range(high, low, close, expected):
    assert upper_quartile_close(high, low, close) is expected


def test_registered_checks_require_both_periods_and_tails():
    def group(wins, ret):
        return {"n": 40, "net": np.float64(ret), "wins": wins}

    base = {"periods": {"train": group(14, -12), "late": group(17, 10), "full": {"dd": 30}}}
    trial = {"periods": {"train": group(15, -5), "late": group(19, 20),
                         "full": {"n": 80, "dd": np.float64(30)}}, "drop3_exact_pct": .01}
    checks = opt.passed_checks(base, trial)
    assert all(json.loads(json.dumps(checks)).values())
    trial["drop3_exact_pct"] = 0
    trial["periods"]["train"] = group(14, -12)
    trial["periods"]["full"]["dd"] += .01
    checks = opt.passed_checks(base, trial)
    assert {k for k, v in checks.items() if not v} == {"train_win", "train_return", "dd", "drop3"}


def test_nav_respects_carry_and_exit_year(monkeypatch):
    monkeypatch.setattr(opt, "PERIODS", {
        "train": ("20240101", "20241231"), "late": ("20250101", "20251231"),
        "full": ("20240101", "20251231"),
    })
    trade = dict(c="600000.SH", d="20241231", x="20250102", entry_px=10, exit_px=10.01)
    market = {"20241231": {"600000.SH": {"close": 11}}, "20250102": {}}
    result, nav = opt.evaluate({"open_positions": [], "trades": [trade]}, market, .4)
    p = result["periods"]
    assert p["train"]["n"] == 0 and p["train"]["net"] > 0
    assert p["late"]["n"] == 1 and p["late"]["win"] == 0 and p["late"]["net"] < 0
    assert nav["net_nav"][-1] == pytest.approx(1.001 * .996)
    assert result["drop3_exact_pct"] is None


def test_paired_resampling_compares_the_same_quarters():
    base = {"days": ["20241231", "20250103"], "net_nav": [1, 1.1]}
    trial = {"days": base["days"], "net_nav": [2, 1.1]}
    a = opt.paired_quarters(base, trial)
    assert a == opt.paired_quarters(base, trial)
    assert a["better"] == a["worse"] == 1
    assert a["relative_wealth_pct"] == pytest.approx({"2024Q4": 100, "2025Q1": -50})
    assert opt.paired_quarters(base, base)["positive_resamples_pct"] == 0
    with pytest.raises(ValueError):
        opt.paired_quarters(base, {**trial, "days": ["20241231", "20250102"]})


def test_entry_mode_and_research_seal_precede_replay(monkeypatch):
    monkeypatch.setenv("ENTRY_MODE", "close")
    with pytest.raises(ValueError, match="开盘"):
        opt.replay("observed")
    monkeypatch.delenv("ENTRY_MODE")
    monkeypatch.setattr(opt, "END", "20270101")
    with pytest.raises(ValueError, match="封存"):
        opt.replay("upper_quartile")

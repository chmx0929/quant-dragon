"""Codex 自主策略的复核只用合成数据验证时点、交易、选取与封存。"""
from datetime import date, timedelta

import numpy as np
import pytest

from config import fees
from research.discovery import signals, small, study
from research.discovery.dataset import Panel, check_period, save
from research.discovery.portfolio import limit_price, replay, size_at_cap


class Bounds:
    def __init__(self):
        self.stops = {}

    def get(self, code, day):
        return 11.0, 9.0


def panel(n=32):
    days = [(date(2022, 1, 4) + timedelta(days=i)).strftime("%Y%m%d") for i in range(n)]
    codes = ["000001.SZ", "600000.SH"]
    shape = n, len(codes)

    def fill(x):
        return np.full(shape, x, float)

    return Panel(days, codes, np.ones(shape, bool), fill(1), fill(10), fill(11), fill(9),
                 fill(10), fill(10), fill(60_000))


def test_next_open_no_same_day_rotation_and_actual_costs():
    p = panel(5)
    history = replay(p, [0, 1, 1, 1, 1], Bounds(), 1)
    first, second = history["trades"]
    assert [first["entry"], first["exit"], second["entry"], second["exit"]] == p.days[1:]
    assert first["signal"] == p.days[0] and second["signal"] == p.days[2]
    assert first["shares"] == 3800
    assert first["cost"] == fees.buy_cash(38_000, p.codes[0])
    assert first["proceeds"] == fees.sell_cash(38_000, p.codes[0])
    assert first["net_pct"] < 0
    assert first["cash_after"] == pytest.approx(40_000 + first["proceeds"] - first["cost"])
    assert second["initial_cash"] == first["cash_after"]
    assert history["pending"] == p.codes[1]
    assert size_at_cap(1001, 10, p.codes[0], 1) == 0
    assert limit_price(9.99) == 10.28
    shocked = replay(p, [0, 1, 1, 1, 1], Bounds(), 1, slip_mult=2)
    assert shocked["equity"][-1] < history["equity"][-1]


@pytest.mark.parametrize("kind, reason", [
    ("st", "entry_ineligible"), ("no_ref", "no_reference"), ("halt", "buy_halt"),
    ("upper", "buy_limit"), ("at_cap", "buy_cap"), ("missing", "buy_no_open"),
])
def test_entry_rejections_expire(kind, reason):
    p, bounds = panel(4), Bounds()
    if kind == "st":
        p.valid[1, 0] = False
    elif kind == "no_ref":
        p.pre_close[1, 0] = np.nan
    elif kind == "halt":
        bounds.stops[(p.days[1], p.codes[0])] = ["09:25-10:00"]
    else:
        p.open[1, 0] = {"upper": 11, "at_cap": 10.30, "missing": np.nan}[kind]
    out = replay(p, [0, -1, -1, -1], bounds, 1)
    assert not out["trades"] and not out["position"]
    assert out["skips"] == {reason: 1}


def test_blocked_sales_delay_without_losing_pending_exit():
    p, bounds = panel(6), Bounds()
    p.open[2, 0] = 9
    bounds.stops[(p.days[3], p.codes[0])] = [""]
    p.open[4, 0] = p.close[4, 0] = np.nan
    out = replay(p, [0] * 6, bounds, 1)
    (trade,) = out["trades"]
    assert trade["exit"] == p.days[5]
    assert trade["exit_signal"] == p.days[1]
    assert trade["deferred"] == 3
    assert out["skips"] == {"sell_limit": 1, "sell_halt": 1, "sell_no_open": 1, "last_mark_used": 1}


@pytest.mark.parametrize("horizon,close,age,trigger", [
    (4, 10.29, 4, "time"), (4, 10.30, 1, "gain"), (10, 10.49, 10, "time"),
    (10, 10.5, 1, "gain"), (10, 9.5, 1, "loss"),
])
def test_sell_signal_at_close_only(horizon, close, age, trigger):
    p = panel(12)
    p.close[1, 0] = close
    out = replay(p, [0] + [-1] * 11, Bounds(), horizon)
    (trade,) = out["trades"]
    assert trade["trigger"] == trigger
    assert trade["exit_signal"] == p.days[age]
    assert trade["exit"] == p.days[age + 1]


def test_factor_ratio_removes_artificial_gap_and_never_changes_quote():
    p = panel(3)
    p.open[2, 0] = p.close[2, 0] = 9.5
    p.factor[2, 0] = 10 / 9.5
    out = replay(p, [0, -1, -1], Bounds(), 1)
    (trade,) = out["trades"]
    assert trade["exit_px"] == 9.5
    assert trade["proceeds"] == pytest.approx(fees.sell_cash(38_000, p.codes[0]))


def test_two_signal_families_use_only_observable_prefix():
    p = panel()
    p.close[21:25, 0] = [9.8, 9.5, 9.1, 9.3]
    p.pre_close[22:26, 0] = p.close[21:25, 0]
    p.close[24, 1] = 10.1
    mv = np.full(p.close.shape, 200_000.0)
    mv[24, 1] = 100_000
    d1, d2 = signals.shortlist(p, p.days[-1]), small.signals(p, mv)
    assert d1["panic"][23] == 0 and d1["repair"][24] == 0
    assert d2["breadth"][24] == 1 and d2["micro"][24] == 1
    p.close[25:] = mv[25:] = np.nan
    for old, new in [(d1, signals.shortlist(p, p.days[24])), (d2, small.signals(p, mv))]:
        for key, x in old.items():
            np.testing.assert_array_equal(new[key][:25], x[:25])
    p.valid[12, :] = False
    assert signals.shortlist(p, p.days[-1])["panic"][23] == -1
    assert small.signals(p, mv)["micro"][24] == -1


def test_shortlist_minimum_count_and_screen_before_score():
    dev = {key: {"n": 30, "score": score} for key, score in zip("abcd", [3, 1, 2, 4])}
    dev["d"]["n"] = 29
    assert study.shortlist_names(dev) == ["a", "c", "b"]
    val = {key: {"n": 10, "score": 0, "win_pct": 49, "net_pct": 10} for key in "abc"}
    assert study.choose(dev, val) == "a" and not study.passes(val["a"])
    val["b"]["win_pct"] = 50
    assert study.choose(dev, val) == "b"
    del val["a"]
    with pytest.raises(ValueError):
        study.choose(dev, val)


def test_yearly_metrics_include_prior_equity_and_open_position():
    account = {"days": ["20241231", "20250102", "20250103"], "equity": [120, 96, 132],
               "initial": 100, "trades": [{"exit": "20250102", "net_pct": -1.2}]}
    row = study.metrics(account, "20250101", "20251231")
    assert row["n"] == 1 and row["win_pct"] == 0
    assert row["net_pct"] == pytest.approx(10)
    assert row["drawdown_pct"] == pytest.approx(20)


def test_prefix_and_seal_fail_closed(tmp_path, monkeypatch):
    p = panel(4)
    current = replay(p, [0] * 4, Bounds(), 1)
    prior = replay(panel(3), [0] * 3, Bounds(), 1)
    monkeypatch.setattr(study, "OUT", tmp_path)
    save(tmp_path / "D01/develop/repair-1.json", prior)
    study.verify_prefix("D01", "develop", "repair-1", current)
    current["trades"][0]["exit_px"] = 8
    with pytest.raises(ValueError, match="过去交易"):
        study.verify_prefix("D01", "develop", "repair-1", current)
    current["equity"][1] += 1
    with pytest.raises(ValueError, match="过去日净值"):
        study.verify_prefix("D01", "develop", "repair-1", current)
    with pytest.raises(ValueError):
        check_period("20270101")

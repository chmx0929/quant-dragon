import numpy as np

from research.rebuild.exit_factorial import BASELINE, OfficialExit, profiles
from research.rebuild.exit_risk_factorial import risk_flags
from research.rebuild.v7_ma_exit import RULES
from research.rebuild import verify_extended_factorial as audit


def test_disabled_rules_do_not_multiply_inactive_weak_threshold():
    grid = profiles()
    assert len(grid) == len(set(grid.values())) == 2400
    assert grid[BASELINE] == RULES
    assert grid["m00_w0__off__off"] == ()
    assert OfficialExit("m08_w3__off__off").required_overrides["sec_weak_days"] == 3


def test_exit_scopes_can_have_different_directions_and_horizons():
    spec = OfficialExit("m00_w0__stock_lost_bull_5_10_20__sector_bear_5_20_60")
    stock = np.r_[np.arange(1., 61.), 1.]
    sector = np.arange(100., 39., -1.)
    assert spec.decide(60, "A", "S", stock, sector, [], False, False) == list(spec.rules)
    assert not spec.decide(60, "A", "S", stock, sector, [], False, True)


def test_close_risk_rules_honor_signal_day_and_sentiment_exception():
    close = np.array([100., 110., np.nan, 104., 94.])
    lock = np.array([False, True, False, True, True])
    flags = dict(risk_flags(close, 100., lock))
    assert flags["stop_loss", 5].tolist() == [False, False, False, False, True]
    assert not flags["trail_give", 5].any()
    assert not flags["take_profit", 8].any()
    assert not flags["max_hold", 3].any()
    unlocked = dict(risk_flags(close, 100., np.zeros_like(lock)))
    assert np.flatnonzero(unlocked["trail_give", 5]).tolist() == [3, 4]
    assert np.flatnonzero(unlocked["take_profit", 8]).tolist() == [1]
    assert np.flatnonzero(unlocked["max_hold", 3]).tolist() == [3, 4]


def test_capacity_cap_preserves_cash_and_half_allocation_on_same_open_rotation():
    days = ["20241230","20241231","20250102","20261204"]
    first = dict(d=days[0], x=days[1], c="A", t="A", entry_px=10., exit_px=20.)
    second = dict(d=days[1], x=days[2], c="B", t="B", entry_px=20., exit_px=10.)
    closed = [first,second]
    market = {days[0]:{"A":{"close":10.}}, days[1]:{"B":{"close":20.}}, days[2]:{},days[3]:{}}
    turnover = {(r["d"],r["c"]):100_000. for r in closed}
    original = audit.ma.f.periods(dict(days=days,net_nav=[1.,1.5,.75,.75]),closed,0.,audit.ma.PERIODS)
    sims = audit.capacity_scenarios(closed,[],turnover,0.,market,days,original)
    assert sims["1pct"]["clipped_entries"] == 2
    assert sims["1pct"]["periods"]["full"]["net"] == .05
    assert sims["5pct"]["periods"]["full"]["net"] == .25

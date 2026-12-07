import pytest

from config import v7
from engine.v7_exit import ExitState, alignment_state, decide, lost_bull


def test_alignment_state_and_lost_bull():
    bull = list(range(1, 22))
    assert alignment_state(bull[:12], (5, 20, 60)) is None
    assert alignment_state(bull[-20:], (5, 10, 20)) == "bull"
    assert lost_bull(bull, (5, 10, 20)) is False


def test_p01_closes_market_break_but_keeps_stock_ma5(monkeypatch):
    monkeypatch.setattr(v7, "DISABLE_SELL_RULES",
                        "market_break,stock_break,sector_weak,sector_dump,sector_drop")
    state = ExitState(close=9, ma7=99, ma_valid=7, stock_exit_ma=10,
                      stock_exit_ma_period=5, market_ok=False)
    decision = decide(state)
    assert decision["action"] == "sell"
    assert "market_break" not in decision["exit_rules"]
    assert decision["rule"] == "stock_break_ma5"


def test_p01_trail_and_max_hold(monkeypatch):
    monkeypatch.setattr(v7, "DISABLE_SELL_RULES", "")
    state = ExitState(close=10, stock_exit_ma=8, stock_exit_ma_period=5,
                      peak_drawdown_pct=-6.0, hold_days=1)
    rules = decide(state)["exit_rules"]
    assert "trail_give" in rules
    state = ExitState(close=10, stock_exit_ma=8, stock_exit_ma_period=5,
                      peak_drawdown_pct=0.0, hold_days=3)
    assert "max_hold" in decide(state)["exit_rules"]


def test_p01_trend_loss_trigger():
    state = ExitState(close=10, stock_exit_ma=8, stock_exit_ma_period=5,
                      stock_trend_lost=True, peak_drawdown_pct=0.0, hold_days=0)
    assert "stock_lost_bull" in decide(state)["exit_rules"]

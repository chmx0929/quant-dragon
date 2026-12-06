import pytest

from research.rebuild.v7_frontier import compare_direct, day_orders, periods, replay


def test_unfilled_first_choice_does_not_promote_second_choice():
    params = dict(pct_b=6, vol_b=1.2, min_amt=100, min_sec_ret5=3, tail30_max=.95,
                  sent_min=35, min_limit_up=40)
    row = dict(pct=6.5, amount=121, mean_amount=100, sector_ret5=3, tail=.95,
               sentiment=35, limit_up=40, buy_day="20260106", code="B", rank=[1.0])
    # A tie keeps original candidate order. Equality at the breakout threshold is rejected.
    rows = [row, dict(row, code="C"), dict(row, pct=6, code="A", rank=[2.0])]
    orders = day_orders(rows, params)
    assert orders == [("20260106", "B")]
    assert replay(orders, {("20260106", "C"): {"c": "C"}}) == ([], [])


def test_position_blocks_new_order_until_actual_sale_then_same_open_can_rotate():
    old = dict(c="X", d="20260717", exit_signal_date="20260717", x="20260721")
    new = dict(c="Z", d="20260721", mark_date="20260722")
    orders = [("20260717", "X"), ("20260720", "Y"), ("20260721", "Z")]
    lots = {orders[0]: old, orders[1]: {}, orders[2]: new}
    assert replay(orders, lots) == ([old], [new])


def test_yearly_nav_inherits_prior_close_and_fee_changes_win():
    nav = {"days": ["20241231", "20250102", "20250103"], "net_nav": [2, 1.8, 2.2]}
    closed = [{"x": "20250102", "entry_px": 10, "exit_px": 10.01}]
    assert periods(nav, closed, .37, {"later": ("20250101", "20251231")}) == {
        "later": {"n": 1, "win": 0., "wins": 0, "net": 10., "dd": 10.}}


def test_legacy_ma_audit_accepts_only_the_requested_label_and_preserves_trade_fields():
    def check(previous, current, period=5):
        official = {"meta": {"params": {"exit_ma": period}}, "trades": [previous], "open_positions": []}
        return compare_direct("audit", official, ([current], []))

    trade = dict(c="X", d="20261201", exit_px=9., exit_rules=["research_exit"])
    named = dict(trade, exit_rules=["stock_break_ma5"])
    assert check(trade, named) == 1
    assert check(dict(trade, exit_rules=["market_break", "stock_dump"]),
                 dict(trade, exit_rules=["market_break", "stock_break_ma5", "stock_dump"])) == 1
    for changed in (dict(named, exit_px=9.1), dict(named, exit_rules=["stock_break_ma9"]),
                    dict(named, exit_rules=["stock_break_ma5", "sector_weak"])):
        with pytest.raises(ValueError):
            check(trade, changed)
    with pytest.raises(ValueError):
        check(trade, named, period=7)

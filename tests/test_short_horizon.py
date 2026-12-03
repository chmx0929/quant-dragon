from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from config import settings
from quant.backtest.short_horizon import (
    ShortConfig, affordable_shares, build_signals, limit_price, select_training, simulate,
)
from scripts import validate_main_path_oos as oos
from scripts.backtest_short_horizon import render_report, run_research


CODE = "600000.SH"


def bar(price=10.0, pre=10.0):
    return dict(open=price, high=price, low=price, close=price, pre_close=pre,
                pct_chg=(price / pre - 1) * 100, amount=500000.0,
                turnover_rate=3.0, circ_mv=500000.0)


def fixture(n=7):
    days = [f"d{i:03d}" for i in range(n)]
    market = {d: {CODE: bar()} for d in days}
    signals = {0: [dict(code=CODE, theme="A", signal_date=days[0], amount_yuan=5e8)]}
    return days, market, signals


class CompletedDateTests(unittest.TestCase):
    def setUp(self):
        import pandas as pd
        self.calendar = pd.DataFrame({"cal_date": ["20260930", "20261008", "20261009"],
                                      "is_open": [1, 1, 1]})
        self.mock = patch.object(settings, "_pro_for_cal")
        self.pro = self.mock.start().return_value
        self.pro.trade_cal.return_value = self.calendar
        self.addCleanup(self.mock.stop)

    def test_preopen_uses_previous_completed_day(self):
        self.assertEqual(settings.latest_trade_date(now=datetime(2026, 10, 9, 9)), "20261008")

    def test_intraday_and_close_boundary(self):
        self.assertEqual(settings.latest_trade_date(now=datetime(2026, 10, 9, 14, 59)), "20261008")
        self.assertEqual(settings.latest_trade_date(now=datetime(2026, 10, 9, 15)), "20261009")

    def test_utc_timezone_and_future_asof(self):
        now = datetime(2026, 10, 9, 1, tzinfo=timezone.utc)
        self.assertEqual(settings.latest_trade_date("20991231", now=now), "20261008")

    def test_holiday_and_explicit_history(self):
        self.assertEqual(settings.latest_trade_date(now=datetime(2026, 10, 8, 9)), "20260930")
        self.assertEqual(settings.latest_trade_date("20260930", now=datetime(2026, 10, 9, 9)), "20260930")

    def test_calendar_failure_is_closed(self):
        self.pro.trade_cal.side_effect = RuntimeError("offline")
        self.assertIsNone(settings.latest_trade_date(now=datetime(2026, 10, 9)))

    def test_adapter_uses_completed_day_and_never_falls_back_to_today(self):
        from datahub.adapters.tushare_adapter import TushareAdapter
        adapter = TushareAdapter()
        adapter._pro = self.pro
        self.assertEqual(adapter.resolve_base_date("20261009", now=datetime(2026, 10, 9, 9)), "20261008")
        self.pro.trade_cal.return_value = self.calendar.iloc[:0]
        with self.assertRaises(RuntimeError):
            adapter.resolve_base_date("20261009", now=datetime(2026, 10, 9, 9))

    def test_empty_ladder_is_not_frozen(self):
        from quant.limit_up import engine
        with patch.object(engine, "TushareAdapter") as adapter, patch.object(engine, "frozen_write_json") as writer:
            adapter.return_value.fetch_limit_up.return_value = []
            adapter.return_value.fetch_kpl.return_value = []
            adapter.return_value.get_st_codes.return_value = set()
            result = engine.run(date="20261008")
            self.assertFalse(result["_validation"]["ok"])
            writer.assert_not_called()


class OosTests(unittest.TestCase):
    def test_first_oos_return_is_included(self):
        self.assertAlmostEqual(oos._sub_ret([100, 110, 121], 1, 3), 21)
        self.assertAlmostEqual(oos._sub_ret([100, 90], 1, 2), -10)

    def test_future_summary_and_curve_do_not_change_training_choice(self):
        r = dict(code="A", equity_curve=[100, 105, 110, 1], trade_win_pct=0, max_drawdown_pct=99)
        before = oos._window_row(r, 0, 3)
        after = oos._window_row({**r, "equity_curve": [100, 105, 110, 9999],
                                "trade_win_pct": 100, "max_drawdown_pct": 0}, 0, 3)
        self.assertEqual((before["ret"], before["dd"], before["win"]),
                         (after["ret"], after["dd"], after["win"]))
        self.assertIsNone(oos._select([before], min_win=50))

    def test_is_win_uses_completed_is_trades_only(self):
        r = dict(code="A", equity_curve=[100] * 6,
                 trades=[dict(entry_idx=1, exit_idx=2, ret=-0.1),
                         dict(entry_idx=2, exit_idx=4, ret=1)])
        self.assertEqual(oos._window_row(r, 0, 3)["win"], 0)

    def test_spearman_ties_are_average_ranks(self):
        self.assertEqual(oos._spearman([1, 1, 1], [1, 2, 3]), 0)
        self.assertAlmostEqual(oos._spearman([1, 1, 2], [1, 1, 2]), 1)


class ShortHorizonTests(unittest.TestCase):
    def test_t_plus_one_and_costs(self):
        d, m, s = fixture()
        for h in (1, 2, 3):
            r = simulate(d, m, s, ShortConfig(hold_days=h))
            self.assertEqual(r["trades"][0]["entry_idx"], 1)
            self.assertEqual(r["trades"][0]["exit_idx"], 1 + h)
            self.assertLess(r["return_pct"], 0)
            self.assertEqual(r["unresolved_positions"], 0)


    def test_stop_loss_triggers_intraday(self):
        d, m, s = fixture()
        m[d[2]][CODE] = {**bar(10), "low": 8.5}
        r = simulate(d, m, s, ShortConfig(hold_days=3, stop_pct=8, exit_mode="open"))
        t = r["trades"][0]
        self.assertEqual(t["exit_reason"], "stop")
        self.assertEqual(t["exit_idx"], 2)
        self.assertAlmostEqual(t["exit_price"], 9.2)

    def test_exit_mode_open_vs_close(self):
        d, m, s = fixture()
        m[d[3]][CODE] = {**bar(10), "open": 10.0, "close": 12.0, "high": 12.0, "low": 10.0}
        open_r = simulate(d, m, s, ShortConfig(hold_days=2, exit_mode="open"))
        close_r = simulate(d, m, s, ShortConfig(hold_days=2, exit_mode="close"))
        self.assertEqual(open_r["trades"][0]["exit_reason"], "time_open")
        self.assertEqual(close_r["trades"][0]["exit_reason"], "time_close")
        self.assertAlmostEqual(open_r["trades"][0]["exit_price"], 10.0)
        self.assertAlmostEqual(close_r["trades"][0]["exit_price"], 12.0)

    def test_limit_up_open_is_not_filled_even_if_later_unlocked(self):
        d, m, s = fixture()
        m[d[1]][CODE] = {**bar(11), "low": 10, "close": 10}
        r = simulate(d, m, s, ShortConfig(hold_days=1))
        self.assertEqual(r["n_trades"], 0)
        self.assertEqual(r["rejects"]["entry_limit_up"], 1)

    def test_limit_down_exit_is_delayed(self):
        d, m, s = fixture()
        m[d[2]][CODE] = bar(9)
        m[d[3]][CODE] = bar(9.1, 9)
        r = simulate(d, m, s, ShortConfig(hold_days=1))
        self.assertEqual(r["trades"][0]["exit_idx"], 3)
        self.assertEqual(r["rejects"]["exit_limit_down"], 1)

    def test_unresolved_positions_are_not_forced_sold(self):
        d, m, s = fixture(4)
        m[d[2]][CODE] = bar(9)
        m[d[3]][CODE] = bar(8.1, 9)
        r = simulate(d, m, s, ShortConfig(hold_days=1))
        self.assertEqual(r["unresolved_positions"], 1)
        self.assertEqual(r["n_trades"], 0)
        self.assertIsNone(select_training([r], 1, 100))

    def test_minimum_commission_never_overdraws_cash(self):
        self.assertEqual(affordable_shares(1001, 10, CODE, ShortConfig()), 0)
        self.assertEqual(affordable_shares(1007, 10, CODE, ShortConfig()), 100)
        d, m, s = fixture()
        r = simulate(d, m, s, ShortConfig(capital=1001, max_positions=1))
        self.assertEqual(r["cash"], 1001)

    def test_future_close_and_volume_do_not_size_open_entry(self):
        d, m, s = fixture()
        before = simulate(d, m, s, ShortConfig(hold_days=1))
        m[d[1]][CODE].update(close=10.5, high=10.5, amount=1)
        m[d[2]][CODE].update(pre_close=10.5)
        after = simulate(d, m, s, ShortConfig(hold_days=1))
        self.assertEqual(before["trades"][0]["cost"], after["trades"][0]["cost"])

    def test_suspension_keeps_last_known_mark(self):
        d, m, s = fixture(4)
        m[d[1]][CODE] = {**bar(), "high": 10.5, "close": 10.5}
        m[d[2]] = {}
        m[d[3]] = {}
        r = simulate(d, m, s, ShortConfig(hold_days=1))
        self.assertEqual(r["equity_curve"][1], r["equity_curve"][2])
        self.assertEqual(r["open_positions"][0]["mark"], 10.5)

    def test_ex_right_bridge_does_not_create_half_loss(self):
        d, m, s = fixture()
        m[d[2]][CODE] = bar(5, 5)
        r = simulate(d, m, s, ShortConfig(hold_days=1))
        self.assertGreater(r["trades"][0]["ret"], -0.01)
        self.assertEqual(r["rejects"]["synthetic_corporate_action"], 1)

    def test_window_does_not_use_previous_window_signal(self):
        d, m, s = fixture()
        r = simulate(d, m, s, ShortConfig(hold_days=1), start=1)
        self.assertEqual(r["n_trades"], 0)

    def test_same_open_sale_does_not_fund_purchase(self):
        d, m, s = fixture()
        other = "600001.SH"
        for day in d:
            m[day][other] = bar()
        s[1] = [dict(code=other, theme="B", signal_date=d[1], amount_yuan=5e8)]
        r = simulate(d, m, s, ShortConfig(hold_days=1, max_positions=1))
        self.assertEqual([t["code"] for t in r["trades"]], [CODE])

    def test_higher_costs_reduce_flat_price_return(self):
        d, m, s = fixture()
        base = simulate(d, m, s, ShortConfig())
        stress = simulate(d, m, s, ShortConfig(extra_slippage_bps=10))
        self.assertLess(stress["return_pct"], base["return_pct"])

    def test_signal_prefix_is_independent_of_future_rows(self):
        d, m, _ = fixture(50)
        for i in range(21, 50):
            m[d[i]][CODE]["amount"] *= 1.3
        lims = {day: {"L1", "L2", "L3"} for day in d}
        members = {"A": {CODE, "L1", "L2", "L3"}}
        full, _ = build_signals(d, m, lims, members)
        prefix, _ = build_signals(d[:30], m, lims, members)
        self.assertTrue(prefix)
        self.assertEqual(prefix, {i: v for i, v in full.items() if i < 30})

    def test_end_to_end_no_edge_selects_cash(self):
        d, m, _ = fixture(80)
        limits = {day: set() for day in d}
        r = run_research(d, m, limits, {"A": {CODE}}, ShortConfig())
        self.assertEqual(r["selection"]["action"], "cash")
        self.assertFalse(r["deployable"])
        self.assertIn("已知局限", render_report(r))

    def test_tick_rounding_and_invalid_parameters(self):
        self.assertEqual(limit_price(10.05, True), 11.06)
        for kwargs in ({"hold_days": 0}, {"capital": float("nan")}, {"capacity": 0}):
            with self.assertRaises(ValueError):
                ShortConfig(**kwargs)

    def test_legacy_stop_cannot_sell_on_locked_down_day(self):
        from scripts.backtest_plan_portfolio import simulate as legacy
        d, m, _ = fixture()
        m[d[2]][CODE] = bar(9)
        m[d[3]][CODE] = bar(9.1, 9)
        plan = {0: [dict(code=CODE, theme="A", buy_high=10, buy_low=9.8,
                         stop=9.5, tp=12, entry_mid=9.9, atr=0.5)]}
        cfg = dict(init_cash=100000, max_pos=1, per_theme=1, max_hold=3,
                   allowed_regimes=("up",))
        r = legacy(cfg, d, m, {}, plan, {day: "up" for day in d})
        self.assertEqual(r["rejects"]["exit_locked"], 1)
        self.assertEqual(r["hold_mean_days"], 2)


if __name__ == "__main__":
    unittest.main()
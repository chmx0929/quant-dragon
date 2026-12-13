import pickle
import json
from datetime import datetime
from decimal import Decimal
import sys

import pandas as pd

from engine.v7_universe import eligible
from research.rebuild.v7_minute_stop import stop_fill
from scripts import quant_v7
from scripts import auction_check
from engine.v7_limits import DailyPriceBounds
from engine.v7_execution import high_open_cutoff, PriceScale


def test_high_open_threshold_uses_actual_price_before_ceiling(tmp_path):
    code = "600000.SH"
    factors = tmp_path / "adj.pkl"
    factors.write_bytes(pickle.dumps({day: {code: factor} for day, factor in [
        ("20220104", 1), ("20230104", 2), ("20261204", 4)]}))
    scale = PriceScale(tmp_path / "marketx_20230104.pkl", factors)
    # 缓存的复权锚在 2023 年，之后发生的除权不应改变历史信号的真实报价。
    actual = scale.raw_close(code, "20220104", 5.005, "20230104")
    assert actual == 10.01
    assert high_open_cutoff(actual, 9.5) == Decimal("10.97")
    assert high_open_cutoff(10, 9.5) == Decimal("10.95")


def test_auction_checks_actual_tick_at_and_below_cutoff(tmp_path, monkeypatch):
    class Time:
        @staticmethod
        def now(tz=None):
            return datetime(2026, 12, 7, 9, 25, tzinfo=tz)

    class Provider:
        def trade_cal(self, **kwargs):
            return pd.DataFrame([{"is_open": 1, "pretrade_date": "20261204"}])

        def stk_auction_o(self, **kwargs):
            return pd.DataFrame([{"trade_date": "20261207", "open": 10., "close": self.price}])

        def stk_limit(self, **kwargs):
            return pd.DataFrame([{"trade_date": "20261207", "pre_close": self.reference, "up_limit": 11.01}])

    pro = Provider()
    monkeypatch.setattr("scripts.backtest_ab_tx._pro", lambda: pro)
    monkeypatch.setattr(auction_check, "datetime", Time)
    monkeypatch.setattr(auction_check, "OUT", tmp_path / "auction.json")
    monkeypatch.setattr(auction_check, "FILTER_ON", False)
    monkeypatch.setattr(auction_check, "archived_candidate", lambda *_: ("600000.SH", "buy", []))
    monkeypatch.setattr(auction_check, "opening_checks", lambda *_: ("", ""))
    monkeypatch.setattr(sys, "argv", ["auction_check"])
    for pro.reference, pro.price, expected, threshold in [
            (10.01, 10.96, "buy", 10.97), (10.01, 10.97, "skip", 10.97), (10., 10.95, "skip", 10.95)]:
        assert auction_check.main() == 0
        output = json.loads(auction_check.OUT.read_text(encoding="utf8"))
        assert (output["verdict"], output["abort_open_above"]) == (expected, threshold)


def test_main_board_and_effective_name_at_the_open():
    master = {"stocks": {"000001.SZ": ("主板", "19910403", ""),
                         "302132.SZ": ("创业板", "20100827", ""),
                         "001010.SZ": ("主板", "20220101", "")},
              "names": {"000001.SZ": [("20261204", "", "*ST测试"), ("19910403", "20261203", "测试")],
                        "302132.SZ": [("20100827", "", "创业板股票")],
                        "001010.SZ": [("20220101", "", "主板存托凭证")]}}
    assert eligible(master, "000001.SZ", "20261203")
    assert not eligible(master, "000001.SZ", "20261204")
    assert not eligible(master, "302132.SZ", "20261203")
    assert not eligible(master, "001010.SZ", "20261203")
    assert not eligible(master, "600000.SH", "20261203")


def test_repeat_refresh_returns_adjusted_quotes(tmp_path, monkeypatch):
    adjusted = tmp_path / "marketx_live.pkl"
    adjusted.write_bytes(pickle.dumps({"20261203": {"x": 10}, "20261204": {"x": 10}}))
    (tmp_path / "marketx_live_raw.pkl").write_bytes(
        pickle.dumps({"20261203": {"x": 20}, "20261204": {"x": 10}}))
    monkeypatch.setattr(quant_v7, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(quant_v7, "LIVE_CACHE", adjusted)
    path, market = quant_v7.refresh_marketx("20261204", lambda _: None)
    assert path == adjusted and market["20261203"]["x"] == 10


def test_opening_risk_uses_trade_day_and_valid_signal(monkeypatch):
    day, prev, code = "20261204", "20261203", "000001.SZ"
    monkeypatch.setattr(auction_check, "load_master", lambda _: {
        "stocks": {code: ("主板", "19910403", "")}, "names": {code: [("19910403", "", "普通股")]}})

    class Provider:
        def trade_cal(self, **kwargs):
            return pd.DataFrame([{"is_open": 1, "pretrade_date": prev}])

        def suspend_d(self, **kwargs):
            assert kwargs["trade_date"] == day
            return pd.DataFrame()

        def stock_st(self, **kwargs):
            assert kwargs["trade_date"] == day
            return pd.DataFrame([{"ts_code": code, "trade_date": day}])

    assert auction_check.opening_checks(Provider(), code, day, "20261202")[0] == "skip"
    assert auction_check.opening_checks(Provider(), code, day, prev) == ("skip", "买入日风险警示名单命中")


def test_price_bound_and_suspension_are_day_and_time_specific():
    p = DailyPriceBounds("20220104", "20261204")
    code, day = "600000.SH", "20261204"
    p.suspensions = {(day, code): ["09:30-10:00"]}
    p.by_code = {code: {day: (11.0, 9.0)}}
    assert p.quote(code, day, {"open": 10}) is None
    assert p.quote(code, day, {"open": 10}, "10:00")["up_limit"] == 11
    assert p.quote(code, "20261203", {"open": 10}) is None


def test_auction_defaults_to_archived_account_plan(tmp_path, monkeypatch):
    monkeypatch.setattr(auction_check, "ROOT", tmp_path)
    day, code, now = "20261203", "600000.SH", datetime(2026, 12, 4, 9, 25)
    folder = tmp_path / "data/live/v7"
    folder.mkdir(parents=True)
    path = folder / f"pick_{day}_200000.json"
    row = {"date": day, "system": "v7", "generated_at": "2026-12-03T20:00:00",
           "candidates": [{"code": code}]}
    for mode in ("full", "unverified", "buy", "rotate"):
        sellers = ["600123.SH"] if mode == "rotate" else []
        row["context"] = {"entry_plan": {"mode": mode, "buy_code": code, "sell_codes": sellers}}
        path.write_text(json.dumps(row))
        expected = mode if mode in ("buy", "rotate") else "quote_only"
        assert auction_check.archived_candidate(day, now) == (code, expected, sellers)
    del row["context"]
    path.write_text(json.dumps(row))
    assert auction_check.archived_candidate(day, now) == (code, "quote_only", [])


def test_intraday_stop_waits_until_sellable_and_unlocked(tmp_path):
    position = {"date": "20260105", "entry": 20.0, "code": "600123.SH"}
    quote = {"low": 16.2, "pre_close": 18.0, "open": 18.5, "down_limit": 32.4}
    times = pd.date_range("20260106 09:30", periods=240, freq="min")
    bars = pd.DataFrame({"trade_time": times, "open": 36., "low": 36., "vol": 1.})
    bars.loc[0, ["open", "low"]] = [37.0, 35.5]
    bars.loc[1, ["open", "low"]] = [32.4, 32.4]
    bars.loc[2, ["open", "low"]] = [33.0, 33.0]
    bars.to_parquet(tmp_path / "600123_SH.parquet")
    assert stop_fill(position, "20260105", quote, .5, "测试", 10, tmp_path) == (False, None, None)
    assert stop_fill(position, "20260106", quote, .5, "测试", 10, tmp_path) == (True, "09:32", 16.5)
def test_paired_study_uses_official_opening_bound_in_adjusted_price_space(tmp_path):
    import pickle
    from engine.v7_execution import PriceScale
    from engine.v7_limits import DailyPriceBounds
    from scripts.study_v7_rank_pairs import buy_leg

    code, date = "600000.SH", "20220211"
    master = {"stocks": {code: ("主板", "19900101", "")},
              "names": {code: [("19900101", "", "普通股")]}}
    factors = tmp_path / "factors.pkl"
    factors.write_bytes(pickle.dumps({"20220210": {code: 1}, "20261204": {code: 2}}))
    scale = PriceScale(tmp_path / "marketx_live.pkl", factors)
    bounds = DailyPriceBounds(date, date)
    bounds.suspensions = {}
    bounds.by_code = {code: {date: (10.9, 9.1)}}
    row = {"open": 5.45, "pre_close": 5.0}
    leg = buy_leg(master, bounds, scale, code, date, row, 5.0)
    assert leg["price_scale"] == .5 and leg["reason"] == "limit_up_at_open"
    row["open"] = 5.44
    assert buy_leg(master, bounds, scale, code, date, row, 5.0)["reason"] == "filled"
    bounds.suspensions = {(date, code): [""]}
    assert buy_leg(master, bounds, scale, code, date, row, 5.0)["reason"] == "suspended_at_open"

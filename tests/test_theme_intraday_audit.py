"""盘中主题时间边界、价格口径、回放及核心票展示。全离线，无外部接口。"""

from types import SimpleNamespace

import numpy as np
import pytest

from research.theme_intraday.scripts.backtest_minute_v7 import (
    calendar,
    correlated,
    entry,
    first_limit,
    settle,
    unique_orders,
    stats,
    simulate,
)
from research.theme_intraday.scripts.build_core_history_full import episodes
from research.theme_intraday.scripts.fetch_ths_daily_full import merge_series
from scripts.feishu_theme_core_sync import build_rows


def test_peak_is_not_a_confirmation_and_filter_is_applied():
    days = ["01", "02", "03", "04", "05", "06", "07", "08"]
    waves = list(episodes(days, [100, 110, 115, 112, 105, 109, 115, 129]))
    assert [(s, p, c) for s, p, _, c in waves] == [("01", "03", "05"), ("05", "08", None)]
    assert not list(episodes(days[:3], [100, 130, 100]))  # 仅两个交易日
    assert not list(episodes(days[:4], [100, 110, 114, 100]))
    known = [{"confirmed": e[3]} for e in waves]
    assert list(calendar(days, {"02": known})) == ["06", "07", "08"]
    assert list(calendar(days, {"06": known})) == ["07", "08"]
    assert not calendar(days, {"01": [{"confirmed": None}]})


def test_limit_uses_absolute_raw_price_and_actual_volume():
    bars = [(570, 49.55, 49.57, 100, 4957), (571, 54.12, 54.12, 0, 0)]
    # 603220.SH 2023-11-21，前复权昨收 37.27 曾导致虚假涨停。
    assert first_limit(bars, 54.12) is None
    assert first_limit([*bars, (630, 54.12, 54.12, 100, 5412)], 54.12) == 630
    assert first_limit([(631, 54.12, 54.12, 100, 5412)], 54.12) is None


def morning():
    return np.array([[t, 10, 10, 100, 1000] for t in range(570, 606)], dtype=float)


def test_vwap_uses_pre_signal_bars_and_entry_waits_one_minute():
    bars = morning()
    bars[30] = [600, 10.50, 10.50, 100, 1050]
    bars[31] = [601, 10.10, 9.99, 100, 999]
    bars[32] = [602, 10.02, 10.20, 100, 1020]
    bars[33] = [603, 10.23, 10.30, 100, 1030]
    assert entry(bars, 595, (11, 9), "touch") == {
        "signal_time": "10:01",
        "entry_time": "10:02",
        "entry": 10.02,
    }
    assert entry(bars, 595, (11, 9), "confirm")["entry"] == 10.23
    assert entry(bars[:33], 595, (11, 9), "confirm") is None
    assert entry(bars, 603, (11, 9), "touch")["signal_time"] == "10:04"


@pytest.mark.parametrize("column,value", [(0, 602), (1, 11), (1, 9), (3, 0), (3, np.nan), (4, 0)])
def test_no_fill_missing_locked_or_zero_volume(column, value):
    bars = morning()
    bars[31, column] = value
    assert entry(bars, 598, (11, 9), "touch") is None


def test_t_plus_one_rolls_suspension_and_limit_down_then_adjusts():
    market = SimpleNamespace(
        days=["01", "02", "03", "04"],
        index={"01": 0},
        factors={"01": {"X": 1}, "03": {"X": 2}, "04": {"X": 2}},
        raw={"03": {"X": {"open": 4.5}}, "04": {"X": {"open": 5.5}}},
    )
    bounds = SimpleNamespace(end="04", halts={("02", "X"): [""]}, get=lambda c, d: (6, 4.5))
    result = settle(market, bounds, "X", "01", 10)
    assert result["ret"] == pytest.approx(0.0963)
    assert result["delayed_days"] == 2
    bounds.get = lambda c, d: None
    pending = settle(market, bounds, "X", "01", 10)
    assert stats([pending])["unresolved"] == 1
    assert stats([pending])["win"] is None


def test_same_day_overlapping_themes_keep_first_order_per_strategy():
    x = dict(
        membership="correlation", strategy="touch", date="01", code="X", theme="B", entry_time="10:04"
    )
    y = dict(x, theme="C", entry_time="10:02")
    z = dict(x, strategy="confirm")
    assert list(unique_orders([x, y, z])) == [y, z]


def sample():
    codes = ["600001.SH", "002261.SZ", "300123.SZ", "600002.SH"]
    master = {
        "through": "04",
        "stocks": {c: ("主板", "01", "") for c in codes},
        "names": {c: [("02", "", "*ST测试" if c == "002261.SZ" else "测试")] for c in codes},
    }
    cores = [{"role": r, "code": c} for c, r in zip(codes, ["龙头", "中军", "弹性", "前排"])]
    return master, dict(code="index", theme="主题", confirmed="03", start="01", peak="02", cores=cores)


def test_core_sheet_filters_st_board_and_unfinished_waves():
    master, wave = sample()
    rows = build_rows([wave, dict(wave, confirmed=None), dict(wave, confirmed="05")], master, "04")
    assert [r[2] for r in rows] == ["600001.SH", "600002.SH"]
    assert [r[6] for r in rows] == [1, 1]
    with pytest.raises(ValueError):
        build_rows([wave], master, "05")


def test_signal_day_st_and_non_mainboard_never_generate_an_entry(monkeypatch):
    from collections import Counter
    from research.theme_intraday.scripts import backtest_minute_v7 as replay

    master, wave = sample()
    market = SimpleNamespace(master=master, index={"04": 0})
    bounds = SimpleNamespace(halts={}, get=lambda c, d: (11, 9))

    def frames(c, dates):
        b = morning()
        if c == "600001.SH":
            b[0, 2] = 11
        return {"04": b}

    monkeypatch.setattr(replay, "minute_days", frames)
    diag = {"static": Counter()}
    assert not list(simulate(market, bounds, "主题", {"static": {"04": ("", wave)}}, diag))
    assert diag["static"]["events"] == 1
    assert diag["static"]["ineligible"] == 2


def test_price_proxy_excludes_wave_and_an_incomplete_lookback():
    days = [f"{i:02d}" for i in range(63)]
    master, _ = sample()
    market = SimpleNamespace(
        days=days,
        index={d: i for i, d in enumerate(days)},
        master=master,
        raw={
            d: {"600001.SH": {"pct_chg": i % 2}, "002261.SZ": {"pct_chg": i % 2}}
            for i, d in enumerate(days)
        },
    )
    prices = {d: 100 + i for i, d in enumerate(days)}
    assert correlated(market, prices, "61") == ["600001.SH"]
    del prices["61"], prices["62"], market.raw["61"], market.raw["62"]
    assert correlated(market, prices, "61") == ["600001.SH"]
    del prices["00"]
    assert correlated(market, prices, "61") == []


def test_index_refresh_merges_partial_payload_and_deduplicates():
    prior = {"dates": ["01", "02"], "close": [10, 11]}
    series = merge_series(prior, ["03", "02", "04"], [12, 10.9, np.nan], "指数")
    assert series == {"dates": ["01", "02", "03"], "close": [10, 10.9, 12], "name": "指数"}


def test_bounds_merge_only_fills_gaps_and_respects_end_of_halt_coverage(tmp_path, monkeypatch):
    from datahub.pickle_io import write_pickle
    from research.theme_intraday.scripts import backtest_minute_v7 as replay

    shared = tmp_path / "limit/price_bounds"
    extra = tmp_path / "theme_intraday/limits"
    shared.mkdir(parents=True)
    extra.mkdir(parents=True)
    monkeypatch.setattr(replay, "DATA", tmp_path)
    monkeypatch.setattr(replay, "EXTRA", extra)
    days = ["20261207", "20261208", "20261209"]
    write_pickle(shared / "suspensions_20261207_20261207.pkl", {})
    write_pickle(shared / "X_20261207_20261207.pkl", {days[0]: (11, 9)})
    write_pickle(extra / "limits_20261207.pkl", {"X": (33, 27)})
    write_pickle(extra / "limits_20261208.pkl", {"X": (22, 18)})
    write_pickle(extra / "stops_20261208.pkl", {(days[1], "Y"): [""]})
    bounds = replay.Bounds(days)
    assert bounds.end == days[1]
    assert bounds.get("X", days[0]) == (11, 9)
    assert bounds.get("X", days[1]) == (22, 18)
    assert bounds.halts[days[1], "Y"] == [""]
    assert bounds.get("X", days[2]) is None


def test_offline_auxiliary_official_bounds_crosscheck(tmp_path, monkeypatch):
    import json
    import pytest
    from datahub.pickle_io import write_pickle
    from research.theme_intraday.scripts import backtest_minute_v7 as replay

    shared = tmp_path / "limit/price_bounds"
    shared.mkdir(parents=True)
    aux = tmp_path / "subjective_inputs/limits"
    aux.mkdir(parents=True)
    monkeypatch.setattr(replay, "DATA", tmp_path)
    monkeypatch.setattr(replay, "EXTRA", tmp_path / "empty")
    days = ["20261207", "20261208", "20261209"]
    write_pickle(shared / "suspensions_20261207_20261209.pkl", {})
    write_pickle(shared / "X_20261207_20261207.pkl", {days[0]: (11, 9)})
    quotes = {days[0]: [11, 9], days[1]: [22, 18], days[2]: [99999.999, 0.01]}
    (aux / "X.json").write_text(json.dumps(quotes))
    reader = replay.Bounds(days)
    assert reader.get("X", days[1]) == (22, 18)
    assert reader.get("X", days[2]) is None
    assert reader.aux_checks == 1 and reader.auxiliary == {"X"}
    quotes[days[0]] = [12, 9]
    (aux / "X.json").write_text(json.dumps(quotes))
    with pytest.raises(ValueError, match="冲突"):
        replay.Bounds(days).get("X", days[0])


def test_supplement_rejects_mislabeled_official_limits():
    import pandas as pd
    from research.theme_intraday.scripts.backtest_minute_v7 import official_limits

    frame = pd.DataFrame([dict(trade_date="20261207", ts_code="X", up_limit=11, down_limit=9)])
    pro = SimpleNamespace(stk_limit=lambda **kwargs: frame)
    assert official_limits(pro, code="X", start="20261207", end="20261211") == {"20261207": (11.0, 9.0)}
    with pytest.raises(ValueError):
        official_limits(pro, code="Y", start="20261207", end="20261211")
    with pytest.raises(ValueError):
        official_limits(pro, day="20261208")


def test_supplement_minute_cache_sorts_and_stays_offline(tmp_path, monkeypatch):
    import pandas as pd
    from research.theme_intraday.scripts import backtest_minute_v7 as replay

    monkeypatch.setattr(replay, "EXTRA", tmp_path)
    frame = pd.DataFrame(
        dict(
            ts_code="X",
            trade_time=pd.date_range("2026-12-10 09:30", periods=121, freq="min")[::-1],
            open=10.0,
            close=10.0,
            vol=100.0,
            amount=1000.0,
        )
    )
    reader = SimpleNamespace(
        pro=SimpleNamespace(stk_mins=lambda **kwargs: frame), supplement_from="20261207"
    )
    result = replay.Bounds.missing_bars(reader, "X", "20261210")
    assert list(result[:, 0]) == list(range(570, 691))
    with pytest.raises(ValueError):
        replay.Bounds.missing_bars(reader, "Y", "20261210")
    reader.pro = None
    assert np.array_equal(result, replay.Bounds.missing_bars(reader, "X", "20261210"))
    assert replay.Bounds.missing_bars(reader, "Y", "20261210") is None

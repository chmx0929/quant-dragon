"""分钟补数离线回归，模拟行情和所有文件均限制在临时目录。"""

import json
import pickle
import sys

import pandas as pd
import pytest

from scripts import backfill_minutes as backfill, refresh_minutes_daily as refresh

A, B = "000001.SZ", "600000.SH"
DAYS = ["20261204", "20261207", "20261208"]


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "PROG", tmp_path / "backfill_progress.json")
    monkeypatch.setattr(backfill, "DAILY", tmp_path / "daily.pkl")
    monkeypatch.setattr(backfill, "OUT", tmp_path / "by_stock")
    monkeypatch.setattr(backfill.time, "sleep", lambda s: None)
    backfill.OUT.mkdir()
    market = {d: {A: {}} for d in DAYS}
    market[DAYS[-1]][B] = {}
    backfill.DAILY.write_bytes(pickle.dumps(market))
    return tmp_path / "backfill_progress_all_0_1.json"


def bars(code, day):
    base = pd.Timestamp(day).strftime("%Y-%m-%d")
    return pd.DataFrame(
        {
            "ts_code": code,
            "trade_time": [f"{base} {t}" for t in sorted(backfill.TICKS)],
            "open": 10.0,
            "low": 10.0,
            "high": 10.0,
            "close": 10.0,
            "vol": 100.0,
            "amount": 1000.0,
        }
    )


class FakeSource:
    def __init__(self, missing=()):
        self.requested = []
        self.missing = missing

    def stk_mins(self, ts_code, freq, start_date, end_date):
        assert freq == "1min" and start_date[:10] == end_date[:10]
        day = start_date[:10].replace("-", "")
        self.requested.append((ts_code, day))
        return None if (ts_code, day) in self.missing else bars(ts_code, day)


def simulate(path, source, codes=(A, B), batch_size=0):
    days, active = backfill.sessions()
    # 周末到周末，B 在最后一个交易日才上市。
    return backfill.process(codes, days, active, "20261129", "20261212", path, batch_size, 1, lambda: source)


def test_market_session_version_includes_new_listing(store):
    days, active = backfill.sessions()
    assert days == DAYS and active == {A: "111", B: "001"}
    market = {d: {A: {}} for d in DAYS}
    market["20261209"] = {B: {}, "600002.SH": {}}
    backfill.DAILY.write_bytes(pickle.dumps(market))
    assert backfill.sessions()[1]["600002.SH"] == "0001"
    assert "600002.SH" in json.loads((store.parent / "_universe_all.json").read_text())


def test_missing_middle_day_is_retried_without_replacing_others(store):
    source = FakeSource({(A, DAYS[1])})
    assert simulate(store, source) == 1
    assert source.requested == [(A, d) for d in DAYS] + [(B, DAYS[-1])]
    assert refresh.coverage(DAYS[1]) == (0, 1)
    assert refresh.coverage(DAYS[-1]) == (2, 2)
    source = FakeSource()
    assert simulate(store, source) == 0
    assert source.requested == [(A, DAYS[1])]
    assert refresh.coverage(DAYS[1]) == (1, 1)
    assert len(pd.read_parquet(backfill.OUT / "000001_SZ.parquet")) == 241 * 3
    assert simulate(store, source) == 0 and len(source.requested) == 1
    (backfill.OUT / "000001_SZ.parquet").unlink()
    assert refresh.coverage(DAYS[1]) == (0, 1)


def test_legacy_end_only_progress_is_verified_locally(store):
    old = {A: {"done_end": DAYS[-1], "rows": 482}}
    backfill.PROG.write_text(json.dumps(old), encoding="utf-8")
    path = backfill.OUT / "000001_SZ.parquet"
    pd.concat([bars(A, DAYS[0]), bars(A, DAYS[-1])]).to_parquet(path, index=False)
    source = FakeSource()
    assert simulate(store, source, (A,)) == 0
    assert source.requested == [(A, DAYS[1])]
    assert json.loads(backfill.PROG.read_text()) == old
    assert refresh.coverage(DAYS[-1]) == (1, 2)
    assert refresh.coverage(DAYS[0]) == (1, 1)


def test_bad_data_never_marks_complete(store):
    good = bars(A, DAYS[0])
    assert backfill.complete_days(good.iloc[::-1], A, DAYS) == {DAYS[0]}
    for frame in [
        None,
        good.iloc[:-1],
        pd.concat([good.iloc[:-1], good.iloc[:1]]),
        good.assign(close=float("nan")),
        good.assign(amount=-1),
    ]:
        assert not backfill.complete_days(frame, A, DAYS)
    with pytest.raises(ValueError):
        backfill.complete_days(good, B, DAYS)
    with pytest.raises(ValueError):
        backfill.fetch_days(FakeSource(), A, DAYS, 0)


def test_max_stocks_does_not_starve_later_codes(store):
    source = FakeSource({(A, DAYS[0])})
    assert simulate(store, source, batch_size=1) == 1
    source.requested.clear()
    assert simulate(store, source, batch_size=1) == 0
    assert source.requested == [(B, DAYS[-1])]


@pytest.mark.parametrize("flags", [["--chunk-days", "-1"], ["--shard", "2/2"], ["--shard", "1/0"]])
def test_invalid_args_rejected_before_connect(store, monkeypatch, flags):
    monkeypatch.setattr(sys, "argv", ["backfill_minutes.py", *flags])
    with pytest.raises(SystemExit) as exc:
        backfill.main()
    assert exc.value.code == 2


def test_daily_refresh_does_not_hide_one_missing_code(store, monkeypatch):
    hits = []
    monkeypatch.setattr(refresh, "coverage", lambda d: (99, 100))
    monkeypatch.setattr(refresh, "published", lambda d: hits.append(d) or False)
    monkeypatch.setattr(sys, "argv", ["refresh_minutes_daily.py"])
    assert refresh.main() == 0
    assert hits == [DAYS[-1]]


def test_daily_refresh_changes_shards_without_redownloading_verified_codes(store):
    source = FakeSource()
    assert simulate(store, source, (A,)) == 0
    other = store.with_name("backfill_progress_all_0_2.json")
    source.requested.clear()
    days, active = backfill.sessions()
    assert backfill.process([A, B], days, active, DAYS[-1], DAYS[-1], other, 0, 1, lambda: source) == 0
    assert source.requested == [(B, DAYS[-1])]
    assert refresh.coverage(DAYS[-1]) == (2, 2)

"""H01 数据质量、可见时间、主板非 ST、撮合和按日排仓的离线回归。"""

from datetime import datetime, timedelta

import pandas as pd
import pytest

from research.huimaqiang import huimaqiang_portfolio as portfolio
from scripts import feishu_hmq_sync as sync
from scripts import huimaqiang_scan as scan


CODE = "600001.SH"
BOARD = "20261208"
TODAY = "20261210"
QUOTE = {
    "quote_ts": TODAY + "145005",
    "price": "10.5",
    "low": "10",
    "amount_wan": "5",
    "pre_close": "10.6",
    "name": "样本股份",
}


def minute_frame():
    return pd.DataFrame(
        {"open": 10.5, "high": 10.5, "low": 10.0, "close": 10.5, "amount": 1000.0},
        index=portfolio.TICKS,
    )


@pytest.fixture
def data():
    d = scan.Data.__new__(scan.Data)
    d.days = list(pd.bdate_range("2026-11-20", "2026-12-16").strftime("%Y%m%d"))
    d.di = {date: i for i, date in enumerate(d.days)}
    d.master = {
        "through": d.days[-1],
        "stocks": {CODE: ("主板", "20120101", "")},
        "names": {CODE: [("20120101", "", "样本股份")]},
    }
    d.ind = {c: "行业" for c in [CODE, "600002.SH", "600003.SH"]}
    d._sec_cnt, d._up = {}, {}
    d.lim = {day: [] for day in d.days}
    d.lim[BOARD] = [
        {
            "ts_code": code,
            "limit": "U",
            "name": "样本股份",
            "first_time": "92500",
            "open_times": 0,
            "turnover_ratio": 10.0,
        }
        for code in d.ind
    ]
    d.m = {day: {CODE: {"pre_close": 10.5, "close": 10.5, "low": 10.1}} for day in d.days}
    d.m[BOARD][CODE].update(open=10.1, high=11.0, close=11.0, low=10.0, amount=1200)
    d.m["20261209"][CODE].update(pre_close=11.0, close=10.6)
    d.m[TODAY][CODE].update(pre_close=10.6)
    return d


@pytest.mark.parametrize(
    ("key", "bad"),
    [
        ("first_time", ""),
        ("first_time", "9960"),
        ("turnover_ratio", float("nan")),
        ("open_times", float("inf")),
        ("open_times", -1),
        ("name", "*ST样本"),
        ("name", "退市样本"),
    ],
)
def test_board_rejects_bad_data(data, key, bad):
    data.lim[BOARD][0][key] = bad
    assert not scan.first_board_ok(data, CODE, BOARD)[0]


def test_board_requires_history_and_main_board(data):
    assert scan.first_board_ok(data, CODE, BOARD)[0]
    data.master["stocks"][CODE] = ("创业板", "20120101", "")
    assert not scan.first_board_ok(data, CODE, BOARD)[0]
    data.master["stocks"][CODE] = ("主板", "20120101", "")
    del data.lim["20261203"]
    assert not scan.first_board_ok(data, CODE, BOARD)[0]


def test_entry_day_name_checked_again(data):
    base, k = next(scan.candidates(data, TODAY))
    snap = scan.snapshot(minute_frame())
    assert scan.signal(data, base, k, TODAY, snap)[0]
    data.master["names"][CODE].insert(0, (TODAY, "", "*ST样本"))
    assert not scan.signal(data, base, k, TODAY, snap)[0]
    assert not scan.signal(data, base, k, TODAY, dict(snap, name="退市样本", pre_close=10.6), live=True)[0]


def test_current_close_unseen_ex_dividend_and_no_locked_entry(data):
    base, k = next(scan.candidates(data, TODAY))
    data.m[TODAY][CODE] = {"pre_close": 5.3, "close": None, "low": 0.0, "amount": 1e9}
    snap = dict(price=5.25, low=5.0, amount_k=400, px_time="14:50")
    hit, _ = scan.signal(data, base, k, TODAY, snap)
    assert hit["upper"] == pytest.approx(5.25)
    assert hit["precheck"]["listed_ok"] is None
    assert scan.signal(data, base, k, TODAY, dict(snap, price=5.83))[0] is None
    assert not scan.judge(base, dict(snap, price=float("inf")), 2)[0]


def test_snapshot_must_be_complete_and_never_uses_future():
    frame = minute_frame()
    snap = scan.snapshot(frame)
    assert snap["amount_k"] == len(scan.TICKS)
    frame.loc["14:51":, ["amount", "low", "close"]] = float("nan")
    assert scan.snapshot(frame) == snap
    assert scan.snapshot(frame.drop("14:50")) is None
    assert scan.snapshot(frame.drop("10:00")) is None
    assert scan.snapshot(pd.concat([frame, frame.loc[["10:00"]]])) is None
    frame.loc["10:00", "amount"] = float("nan")
    assert scan.snapshot(frame) is None


def test_replay_counts_corrupt_file(data, monkeypatch, tmp_path):
    monkeypatch.setattr(scan, "MINUTE_DIR", tmp_path)
    (tmp_path / "600001_SH.parquet").write_bytes(b"not a parquet")
    hits, meta = scan.replay_range(data, TODAY, TODAY)
    assert hits == []
    assert meta["n_no_minute"] == meta["n_incomplete_snapshots"] == 1


def test_replay_zero_amount_is_not_missing_data(data, monkeypatch):
    frame = minute_frame()
    frame["amount"] = 0.0
    monkeypatch.setattr(scan, "read_minutes", lambda code, days: {TODAY: frame})
    hits, meta = scan.replay_range(data, TODAY, TODAY)
    assert hits == []
    assert meta["n_no_amount"] == 1 and meta["n_incomplete_snapshots"] == 0


def test_independent_calendar_checks_both_caches(data):
    dates = [d for d in data.days if d < TODAY][-10:]
    assert not scan.stale_sources(data, dates)
    data.days = dates[:-1]
    del data.lim[dates[-1]]
    assert scan.stale_sources(data, dates) == ["marketx_live_raw", "limit_list"]


def test_wait_for_quote_and_reject_stale_clock(data):
    t = datetime(2026, 12, 10, 14, 46)

    def wait(seconds):
        nonlocal t
        t += timedelta(seconds=seconds)

    def fetch(codes):
        assert t.strftime("%H:%M") == "14:50"
        return {c: QUOTE for c in codes}, 0

    payload, rc = scan.scan_live(data, TODAY, lambda: t, fetch, wait)
    assert not rc and len(payload["signals"]) == payload["candidate_pool"] == 1
    assert payload["signals"][0]["snap_amount_k"] == 50
    stale = dict(QUOTE, quote_ts=TODAY + "144959")
    fail, rc = scan.scan_live(data, TODAY, lambda: t, lambda c: ({CODE: stale}, 0))
    assert rc == 1 and fail["skipped"] == "invalid_quotes"
    t += timedelta(minutes=1)
    assert scan.scan_live(data, TODAY, lambda: t, fetch)[0]["skipped"] == "outside_window"


def test_t_plus_one_gap_lock_and_suspension(data, monkeypatch):
    entry_day = minute_frame()
    entry_day.loc["14:52", "low"] = 1
    entry_day.loc["14:51", "open"] = 10.51
    hit = {"code": CODE, "entry_date": TODAY, "entry": 10.5, "board_date": BOARD, "k": 2, "pre_close": 10.6}
    locked = minute_frame()
    locked[["open", "close", "high", "low"]] = 9.45
    del data.m["20261214"][CODE]  # 停牌
    data.m["20261211"][CODE].update(close=9.45)
    data.m["20261215"][CODE].update(pre_close=9.45, close=9.1)
    reopened = minute_frame()
    reopened.loc["09:30", "open"] = 9.1
    frames = {TODAY: entry_day, "20261211": locked, "20261215": reopened}
    monkeypatch.setattr(portfolio, "read_minutes", lambda code, days: frames)
    assert portfolio.simulate(data, hit, TODAY)["exit_date"] is None
    assert portfolio.simulate(data, hit, "20261214")["exit_date"] is None
    trade = portfolio.simulate(data, hit, "20261215")
    assert trade["entry"] == 10.51
    assert trade["exit_date"] == "20261215" and trade["exit_px"] == 9.1
    assert trade["reason"] == "stop" and trade["ret"] < -10
    entry_day.loc["14:51", "open"] = 11
    assert portfolio.entry_fill(hit, entry_day) is None


def test_single_position_and_rank_never_use_returns():
    hit = {"code": CODE, "board_date": BOARD, "entry_date": TODAY, "sector_up": 3, "turnover": 10}
    hits = [hit, dict(hit, code="600009.SH", sector_up=4), dict(hit, entry_date="20261211")]
    rows, _ = portfolio.portfolio(hits, lambda h: dict(h, exit_date=None), lambda h: True)
    assert len(rows) == 1 and rows[0]["code"] == "600009.SH"
    assert portfolio.summarize(rows)["win_pct"] is None


def test_sheet_preserves_candidate_count_and_errors():
    payload = {
        "mode": "live",
        "date": TODAY,
        "candidate_pool": 2,
        "signals": [],
        "exit_code": 1,
        "skipped": "invalid_quotes",
    }
    rows = sync.sheet_rows(payload, "14:50:10")
    assert rows[0][3:6] == ["error", "0", "2"]
    assert len(rows[0]) == len(sync.COLS)


def test_suspended_on_deadline_exits_first_available_minute(data, monkeypatch):
    hit = {"code": CODE, "entry_date": TODAY, "entry": 10.5, "board_date": BOARD, "k": 2, "pre_close": 10.6}
    monkeypatch.setattr(portfolio.H, "MAX_HOLD_DAYS", 1)
    monkeypatch.setattr(portfolio, "read_minutes", lambda code, days: {d: minute_frame() for d in days})
    del data.m["20261211"][CODE]
    trade = portfolio.simulate(data, hit, "20261214")
    assert trade["reason"] == "time"
    assert trade["exit_date"] == "20261214" and trade["exit_time"] == "09:30"

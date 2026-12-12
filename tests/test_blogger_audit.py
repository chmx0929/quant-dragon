"""博主台账、板块和旧文本对照的离线回归；禁止连接外部 API。"""

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json

import numpy as np
import pandas as pd
import pytest

from research.contest.bili_2026.first_board_test import daily_returns
from research.contest.bili_2026.upA_title_backtest import backtest
from research.cross_platform.weibo_kol_portfolio import above_ma20, replay
from research.up_distill.screen_titles import screen
from scripts import blogger_common, feishu_blogger_ledger_sync as ledger, weibo_intraday_scan as scanner
from scripts.feishu_sector_tracker_sync import leader

CODE = "600000.SH"
NAMES = {CODE: "浦发银行", "000001.SZ": "平安银行", "001234.SZ": "*ST样本", "300001.SZ": "创业样本"}
DAY = "20261201"


def master():
    return {
        "stocks": {code: ("主板", "20100101", "") for code in NAMES},
        "names": {code: [("20100101", "", name)] for code, name in NAMES.items()},
        "through": "20261211",
    }


def event(**kwargs):
    return {
        "date": DAY,
        "time": "09:30",
        "blogger": "作者",
        "code": "600000",
        "direction": "买入",
        "mid": "123",
        "url": "https://weibo.com/1/123",
        **kwargs,
    }


def test_classification_filters_wrong_stock_and_retries():
    post = {
        "posted_at": "2026-12-01T09:31:10",
        "mid": "11",
        "blogger": "A",
        "uid": "1",
        "url": "u",
        "text": "看好浦发银行，*ST样本、创业样本，回顾000001",
        "ocr": "",
    }
    items = [post, dict(post, mid="12")]
    results = [
        {
            "i": 1,
            "intent": "forward_buy",
            "stocks": ["浦发银行", "001234", "创业样本", "平安", ""],
            "quote": "看好浦发银行",
        }
    ]
    events, completed = scanner.classify(items, results, NAMES, datetime(2026, 12, 1, 10))
    assert completed == {"11"}
    assert [(e["code"], e["name"]) for e in events] == [(CODE, "浦发银行")]
    assert scanner.classify(items, results * 2, NAMES, datetime(2026, 12, 1, 10)) == ([], set())
    assert scanner.stock_codes({"text": "没有股票", "ocr": ""}, ["600000"], NAMES) == set()
    assert not blogger_common.full_code("600000.SZ")


def test_tracker_dedup_legacy_keys_and_timestamps():
    legacy = event(mid="")
    assert blogger_common.event_key(legacy) == blogger_common.event_key(event(code=CODE))
    rows, values = scanner.tracker(
        [
            event(),
            legacy,
            event(blogger="乙", mid="22", time="09:10"),
            event(blogger="丙", mid="33", time="09:50"),
            event(direction="卖出"),
            event(code="001234"),
        ],
        NAMES,
        DAY,
        datetime(2026, 12, 1, 14),
    )
    assert len(rows) == 1
    assert values[0][1:5] == ["09:10", "09:50", "3", CODE]
    assert values[0][7] == "A"


def test_reference_price_cannot_cross_session_or_precede_detection(monkeypatch):
    data = pd.DataFrame(
        {
            "trade_time": pd.to_datetime(
                [
                    "2026-12-02 09:30",
                    "2026-12-01 09:43",
                    "2026-12-01 09:41",
                    "2026-12-01 09:40",
                    "2026-12-01 09:42",
                ]
            ),
            "close": [20.0, 13.0, 11.0, 10.0, 12.0],
            "vol": [100, 100, 100, 100, 0],
        }
    )
    monkeypatch.setattr(ledger, "day_bars", lambda c, d: data)
    assert ledger.minute_price(event(), CODE)[0] == 10.0
    assert ledger.minute_price(event(posted_at="2026-12-01T09:30:10"), CODE)[0] == 11.0
    assert ledger.minute_price(event(available_at="2026-12-01T09:41:01"), CODE)[0] == 13.0
    assert ledger.minute_price(event(time="14:55"), CODE)[0] is None
    assert ledger.minute_price(event(time="10:00"), CODE)[0] is None


def test_ledger_adjusts_for_splits_and_counts_sell_direction(monkeypatch):
    monkeypatch.setattr(ledger, "minute_price", lambda e, c: (10.0, "test"))
    market = {"2026120" + str(i): {CODE: {"close": 4.5}} for i in range(1, 5)}
    factors = {d: {CODE: 1 if d == DAY else 2} for d in market}
    rows, scores = ledger.build_tables(
        [event(), event(direction="卖出"), event(code="001234")], market, factors, master()
    )
    assert len(rows) == 2
    assert rows[0][4:6] == ["浦发银行", CODE]
    assert rows[1][8:12] == [-10.0, -10.0, None, None]
    assert scores == [["作者", 1, 0.0, -10.0, 1, 100.0, -10.0]]


def test_tracker_replay_returns_and_filters_do_not_use_next_close():
    market = {
        f"202611{i:02d}": {CODE: {"close": 10.0, "pre_close": 10.0, "open": 10.0}} for i in range(1, 25)
    }
    days = sorted(market)
    factors = {d: {CODE: 1.0} for d in days}
    market[days[19]][CODE]["close"] = 11.0
    market[days[20]][CODE]["close"] = 1.0
    assert above_ma20(market, factors, CODE, days, 20)
    market[days[21]][CODE]["open"] = 9.0
    market[days[22]][CODE]["open"] = 10.5
    posts = [{"date": days[19], "personal": True, "full": CODE}]
    counts, trades = replay(posts * 2, market, factors, master())
    assert counts["signals"] == counts["deferred"] == 1
    assert trades[0]["entry"] == days[20] and trades[0]["exit"] == days[22]
    assert trades[0]["net"] == pytest.approx(5 - 0.36908)


def test_sector_gaps_and_missing_latest_quote():
    prices = np.stack([np.arange(1, 151, dtype=float), np.arange(1, 151, dtype=float)])
    prices[:, 40] = np.nan
    prices[1, -1] = np.nan
    i, cap, _, proxy, _ = leader(prices)
    assert i == 0 and cap == pytest.approx(1)
    assert len(proxy) == 149


def test_feishu_chunks_and_error_handling(monkeypatch):
    from scripts import feishu_projects, feishu_track_sheet

    monkeypatch.setattr(feishu_projects, "token", lambda p: p)
    monkeypatch.setattr(feishu_track_sheet, "tenant_token", lambda: "mock")
    writes = []

    def api(request, timeout):
        assert "/blogger/" in request.full_url
        if request.get_method() == "GET":
            return BytesIO(
                json.dumps({"code": 0, "data": {"sheets": [{"title": "测试", "sheet_id": "s"}]}}).encode()
            )
        writes.append(json.loads(request.data)["valueRange"])
        return BytesIO(b'{"code":0}')

    monkeypatch.setattr(blogger_common.urllib.request, "urlopen", api)
    blogger_common.sync_table("测试", ["列1", "列2"], [[1, None]] * 1000, 300)
    assert [(b["range"], len(b["values"])) for b in writes] == [("s!A1:B1000", 1000), ("s!A1001:B1001", 1)]
    assert writes[-1]["values"] == [[1, ""]]
    monkeypatch.setattr(blogger_common.urllib.request, "urlopen", lambda *a, **k: BytesIO(b'{"code":2}'))
    with pytest.raises(RuntimeError):
        blogger_common.sync_table("测试", ["X"], [], 1)


def test_up_volume_control_reachable_and_st_excluded():
    days = [(datetime(2026, 1, 1) + timedelta(days=i)).strftime("%Y%m%d") for i in range(75)]
    market = {
        day: {code: {"close": 10.0, "open": 10.0, "amount": 100.0, "pct_chg": 0.0} for code in NAMES}
        for day in days
    }
    limits = {day: [] for day in days}
    limits[days[60]] = [{"ts_code": code, "limit": "U"} for code in NAMES]
    for code in NAMES:
        market[days[60]][code]["amount"] = 200.0
    market[days[61]][CODE]["amount"] = 220.0
    results = screen(market, limits, master())
    assert len(results["首板放量对照"][3]) == len(results["首板缩量次日"][3]) == 1


def test_up_titles_group_weekend_same_trade_and_match_exact_name():
    market = {day: {CODE: {"close": 10.0, "open": 10.0}} for day in ("20261204", "20261207", "20261208")}
    videos = [
        {
            "pubdate": datetime(2026, 12, i, tzinfo=timezone.utc).timestamp(),
            "bvid": str(i),
            "title": "【观察】：浦发银行、*ST样本、平安",
        }
        for i in (5, 6)
    ]
    report = backtest(videos, market, master())
    assert report["mentions"] == report["eval"] == 2
    assert report["portfolio"]["days"] == 1


def test_up_first_board_uses_only_unlocked_up_limit_events():
    market = {
        day: {code: {"close": 10.0, "open": 10.0} for code in NAMES}
        for day in ("20261204", "20261207", "20261208")
    }
    limits = {"20261204": [{"ts_code": code, "limit": "U", "limit_times": 1} for code in NAMES]}
    market["20261207"]["000001.SZ"]["open"] = 11.0
    result = daily_returns(market, limits, master())
    assert len(result["20261207"]) == 1
    assert result["20261207"][0][0]["ts_code"] == CODE
    limits["20261204"][0]["limit"] = "D"
    assert daily_returns(market, limits, master()) == {}


def test_scan_retries_pending_and_deduplicates_overlapping_windows(monkeypatch, tmp_path):
    import sys
    import types

    state = tmp_path / "state.json"
    journal = tmp_path / "ledger.jsonl"
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/weibo_cookies.json").write_text("[]", encoding="utf8")
    monkeypatch.setattr(scanner, "ROOT", tmp_path)
    monkeypatch.setattr(scanner, "STATE", state)
    monkeypatch.setattr(scanner, "LEDGER", journal)
    monkeypatch.setattr(scanner, "live_names", lambda _: NAMES)
    monkeypatch.setattr(scanner, "watchlist", lambda: {"101": "作者"})
    monkeypatch.setattr(scanner, "classifier_key", lambda: "mock")
    monkeypatch.setitem(sys.modules, "rapidocr_onnxruntime", types.SimpleNamespace(RapidOCR=lambda: None))
    post = {
        "posted_at": "2026-12-01T09:25:12",
        "mid": "11",
        "blogger": "作者",
        "uid": "101",
        "url": "u",
        "text": "看好浦发银行",
        "pics": [],
    }
    monkeypatch.setattr(scanner, "fetch_user", lambda *args: [post])
    writes = []
    monkeypatch.setattr(scanner, "sync_table", lambda *args: writes.append(args[2]))
    monkeypatch.setattr(scanner, "batch", lambda *args: [])
    with pytest.raises(RuntimeError, match="全部分类失败"):
        scanner.scan(datetime(2026, 12, 1, 9, 29), "09:20")
    assert not writes
    assert "11" in json.loads(state.read_text(encoding="utf8"))["pending"]
    monkeypatch.setattr(
        scanner, "batch", lambda *args: [{"i": 1, "intent": "forward_buy", "stocks": ["浦发银行"]}]
    )
    scanner.scan(datetime(2026, 12, 1, 9, 30), None)
    scanner.scan(datetime(2026, 12, 1, 9, 31), "09:20")
    assert len(list(blogger_common.read_events(journal))) == 1
    assert len(writes) == 2 and writes[-1][0][3] == "1"
    assert not json.loads(state.read_text(encoding="utf8"))["pending"]


def test_sector_universe_tracks_risk_changes_and_delisting():
    records = master()
    records["names"][CODE].insert(0, ("20261208", "", "ST样本"))
    records["stocks"]["000001.SZ"] = ("主板", "20100101", "20261208")
    assert set(blogger_common.names_on_day(records, DAY)) == {CODE, "000001.SZ"}
    assert blogger_common.names_on_day(records, "20261208") == {}
    with pytest.raises(ValueError, match="证券主表落后"):
        blogger_common.names_on_day(records, "20261212")
    assert not blogger_common.full_code("001001")


def test_intraday_universe_once_a_day_skips_holiday_and_fails_closed(monkeypatch, tmp_path):
    from datahub import rate_limit

    calls = []

    class Pro:
        def trade_cal(self, *, exchange, start_date, end_date):
            calls.append(("calendar", start_date))
            return pd.DataFrame([{"cal_date": start_date, "is_open": int(start_date != "20261203")}])

        def stock_basic(self, **params):
            calls.append("stock_basic")
            assert params["list_status"] == "L"
            return pd.DataFrame(
                [
                    {"ts_code": c, "market": m, "name": n, "list_date": d}
                    for c, m, n, d in [
                        (CODE, "主板", "样本", "20100101"),
                        ("603778.SH", "主板", "ST国晟", "20100101"),
                        ("000877.SZ", "主板", "ST天山", "20100101"),
                        ("600001.SH", "主板", "未来", "20270101"),
                        ("300001.SZ", "创业板", "样本", "20100101"),
                        ("600002.SH", "主板", "", "20100101"),
                    ]
                ]
            )

    monkeypatch.setattr(blogger_common, "KOL", tmp_path)
    monkeypatch.setattr(rate_limit, "get_pro", lambda: Pro())
    for _ in range(2):
        assert blogger_common.live_names(DAY) == {CODE: "样本"}
    assert calls == [("calendar", DAY), "stock_basic"]
    for _ in range(2):
        assert not blogger_common.live_names("20261203")
    assert len(calls) == 3
    monkeypatch.setattr(Pro, "trade_cal", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="交易日历"):
        blogger_common.live_names("20261204")
    scanner.scan(datetime(2026, 12, 5, 11), None)

"""核心票库盘后更新与只追加档案。仅用离线模拟数据，不读写飞书。"""

import hashlib
import json
import sys
from datetime import datetime, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from research.theme_intraday import core_filter
from research.theme_intraday.scripts import build_core_history_full as history
from scripts import feishu_theme_core_sync as sync

FRIDAY = "20261211"
CLOSE = history.close_time(FRIDAY)
BAR = {"open": 2, "high": 3, "low": 1, "close": 2.2, "amount": 100}


def local():
    return SimpleNamespace(
        days=[FRIDAY],
        master={"through": FRIDAY},
        raw={FRIDAY: {"A": BAR}},
        limit_up={FRIDAY: {"A"}},
        factors={FRIDAY: {"A": 1.5}},
    )


def proof():
    result = history.check_session(local(), {FRIDAY: BAR}, CLOSE)
    result.update(
        started_at=CLOSE.isoformat(),
        sources=history.sources_digest({}),
        index_closes={"X": 12.5},
    )
    return {"through": FRIDAY, "checks": result}


class Source:
    def __init__(self):
        self.quotes = [{"trade_date": FRIDAY, "ts_code": "A", **BAR}]
        self.factors = [{"trade_date": FRIDAY, "ts_code": "A", "adj_factor": 1.5}]
        self.up = [{"trade_date": FRIDAY, "ts_code": "A", "limit": "U"}]
        self.ths = [{"trade_date": FRIDAY, "ts_code": "X", "close": 12.5}]
        self.calendar = {FRIDAY: 1, "20261212": 0, "20261213": 0, "20261214": 1}

    def trade_cal(self, exchange, start_date, end_date):
        assert exchange == "SSE"
        return pd.DataFrame(
            [
                {"cal_date": d, "is_open": o}
                for d, o in self.calendar.items()
                if start_date <= d <= end_date
            ]
        )

    def daily(self, **_):
        return pd.DataFrame(self.quotes)

    def adj_factor(self, **_):
        return pd.DataFrame(self.factors)

    def ths_daily(self, **_):
        return pd.DataFrame(self.ths)

    def limit_list_d(self, limit_type, **_):
        assert limit_type == "U"
        return pd.DataFrame(self.up)


def test_clock_rejects_intraday_even_if_using_yesterdays_data():
    with pytest.raises(ValueError, match="尚未收盘"):
        sync.check_calendar(FRIDAY, CLOSE.replace(hour=14), Source())
    with pytest.raises(ValueError, match="上一日"):
        sync.check_calendar(FRIDAY, CLOSE.replace(day=14, hour=10), Source())
    with pytest.raises(ValueError, match="最近交易日"):
        sync.check_calendar(FRIDAY, CLOSE.replace(day=14, hour=20), Source())
    # 北京时间 15:00 后仍须检查数据。周末补跑仅允许最近一个实际交易日。
    sync.check_calendar(FRIDAY, CLOSE.astimezone(timezone.utc), Source())
    sync.check_calendar(FRIDAY, CLOSE.replace(day=13, hour=8), Source())
    with pytest.raises(ValueError, match="最近交易日"):
        sync.check_calendar("20261212", CLOSE.replace(day=13), Source())


def test_incomplete_calendar_cannot_be_treated_as_holiday():
    source = Source()
    source.calendar.pop("20261214")
    with pytest.raises(ValueError, match="日历不完整"):
        sync.check_calendar(FRIDAY, CLOSE.replace(day=14), source)


@pytest.mark.parametrize("field", ["raw", "factors", "limit_up"])
def test_missing_day_or_factor_stops_build(field):
    market = local()
    getattr(market, field)[FRIDAY].clear()
    with pytest.raises(ValueError):
        history.check_session(market, {FRIDAY: BAR}, CLOSE)


def test_stale_intraday_snapshot_or_indices_block_update():
    with pytest.raises(ValueError, match="收盘前"):
        history.check_session(local(), {FRIDAY: BAR}, CLOSE.replace(hour=12))
    with pytest.raises(ValueError, match="上证指数"):
        history.check_session(local(), {"20261210": BAR}, CLOSE)
    with pytest.raises(ValueError, match="更新证据"):
        history.check_after_close(
            FRIDAY, {"ths/ths_daily_full.pkl": (1, int(CLOSE.timestamp() - 1) * 10**9)}
        )
    for ends in ({}, {"X": FRIDAY}, {"X": FRIDAY, "Y": "20261210"}):
        with pytest.raises(ValueError, match="指数日线不完整"):
            history.check_indices(FRIDAY, ends, ["X", "Y"])
    history.check_indices(FRIDAY, {"X": FRIDAY, "Y": FRIDAY}, ["X"])


@pytest.mark.parametrize("field", ["quotes", "factors", "up", "ths"])
def test_empty_source_cannot_pass_publication(field, monkeypatch):
    monkeypatch.setattr(sync, "source_stamps", lambda: {})
    source = Source()
    setattr(source, field, [])
    with pytest.raises(ValueError, match="未就绪"):
        sync.check_publication(proof(), CLOSE, source)


def test_partial_and_adjusted_daily_data_are_rejected(monkeypatch):
    monkeypatch.setattr(sync, "source_stamps", lambda: {})
    source = Source()
    checks = sync.check_publication(proof(), CLOSE, source)
    assert checks["stocks"] == checks["indices"] == checks["limit_up"] == 1
    source.quotes.append(dict(source.quotes[0], ts_code="B"))
    with pytest.raises(ValueError, match="日线"):
        sync.check_publication(proof(), CLOSE, source)
    source.quotes.pop()
    source.factors[0]["adj_factor"] = 2.0
    with pytest.raises(ValueError, match="复权因子"):
        sync.check_publication(proof(), CLOSE, source)
    source.factors[0]["adj_factor"] = 1.5
    source.up[0]["ts_code"] = "B"
    with pytest.raises(ValueError, match="涨停池"):
        sync.check_publication(proof(), CLOSE, source)
    source.up[0]["ts_code"] = "A"
    source.ths[0]["close"] = 12.55
    with pytest.raises(ValueError, match="指数收盘"):
        sync.check_publication(proof(), CLOSE, source)


def test_reject_intraday_history_legacy_history_and_changed_caches(monkeypatch):
    legacy = {"through": FRIDAY}
    with pytest.raises(ValueError, match="盘后构建证据"):
        sync.check_publication(legacy, CLOSE, Source())
    bad = proof()
    bad["checks"]["started_at"] = CLOSE.replace(hour=12).isoformat()
    with pytest.raises(ValueError, match="早于收盘"):
        sync.check_publication(bad, CLOSE, Source())
    monkeypatch.setattr(sync, "source_stamps", lambda: {"changed": 1})
    with pytest.raises(ValueError, match="行情版本"):
        sync.check_publication(proof(), CLOSE, Source())


def test_only_verified_source_can_publish_dry_run_remains_offline(
    tmp_path, monkeypatch, capsys
):
    from datahub import rate_limit

    output = tmp_path / "history.json"
    output.write_text(json.dumps({"through": FRIDAY, "rows": []}), encoding="utf8")
    monkeypatch.setattr(sync, "OUTPUT", output)
    monkeypatch.setattr(sync, "TYPE_BY_CODE", {})
    monkeypatch.setattr(
        sync, "load", lambda p: [] if "index" in p else {"through": FRIDAY}
    )
    for method in ("publish", "verify_remote", "save_local"):
        monkeypatch.setattr(
            sync, method, lambda *a, **kw: pytest.fail("不应写入或访问远程")
        )
    monkeypatch.setattr(rate_limit, "get_pro", lambda **kw: pytest.fail("预览不应联网"))
    monkeypatch.setattr(sys, "argv", ["sync", "--dry-run"])
    sync.main()
    result = json.loads(capsys.readouterr().out)
    assert result["dry_run"] and not result["source_verified"]
    monkeypatch.setattr(rate_limit, "get_pro", lambda **kw: Source())
    monkeypatch.setattr(sys, "argv", ["sync"])
    with pytest.raises(ValueError, match="盘后构建证据"):
        sync.main()


def test_append_only_archives_exclude_remote_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(sync, "SNAPSHOTS", tmp_path)
    monkeypatch.setattr(sync, "source_stamps", lambda: {})
    content = b"rows"
    checks = sync.check_publication(proof(), CLOSE, Source())
    meta = dict(
        through=FRIDAY,
        generated_at=CLOSE.replace(hour=21).isoformat(),
        schema=sync.HEADER,
        rows=1,
        themes=1,
        csv_sha256=hashlib.sha256(content).hexdigest(),
        checks=checks,
        remote_token="sensitive",
    )
    path = sync.append_snapshot(content, meta)
    assert (path / "core_stock_library.csv").read_bytes() == content
    raw = (path / "core_stock_library.meta.json").read_bytes()
    stored = json.loads(raw)
    assert stored["observed_at"] == meta["generated_at"] and stored["rows"] == 1
    assert (
        stored["through"] == FRIDAY
        and b"sensitive" not in raw
        and "remote_token" not in stored
    )
    with pytest.raises(FileExistsError):
        sync.append_snapshot(content, meta)
    with pytest.raises(ValueError, match="校验失败"):
        sync.append_snapshot(b"changed", meta)
    newer = dict(meta, generated_at=CLOSE.replace(day=12).isoformat())
    assert sync.append_snapshot(content, newer) != path
    assert (path / "core_stock_library.meta.json").read_bytes() == raw


def test_filter_is_pure_and_legacy_wrapper_uses_same_types(monkeypatch):
    monkeypatch.setattr(sync, "TYPE_BY_CODE", {"X": "R"})
    assert not core_filter.excluded("板块甲", "X")
    assert (
        sync.excluded("板块甲", "X")
        == core_filter.excluded("板块甲", "X", {"X": "R"})
        is True
    )
    assert not sync.excluded("同花顺算力主题精选", "X")


def test_build_proofs_feed_publish_checks_and_partial_rebuild_keeps_previous(
    tmp_path, monkeypatch
):
    class AfterClose(datetime):
        @classmethod
        def now(cls, tz=None):
            return CLOSE.replace(hour=20)

    market = local()
    market.history = lambda *args: [
        dict(code="X", theme="板块甲", start="20261201", confirmed=FRIDAY)
    ]
    files = {
        "index/sse_daily.pkl": {FRIDAY: BAR},
        "ths/ths_member.pkl": {"X": ["A", "B", "C", "D", "E"]},
        "ths/ths_index.pkl": [{"ts_code": "X", "type": "N"}],
    }
    output = tmp_path / "history.json"
    monkeypatch.setattr(history, "datetime", AfterClose)
    monkeypatch.setattr(history, "OUTPUT", output)
    monkeypatch.setattr(history, "load", files.__getitem__)
    monkeypatch.setattr(history, "Market", lambda: market)
    monkeypatch.setattr(history, "source_stamps", lambda: {})
    monkeypatch.setattr(sync, "source_stamps", lambda: {})
    prices = {FRIDAY: 12.5}
    monkeypatch.setattr(history, "indices", lambda: [("X", "板块甲", prices, [])])
    history.main()
    original = output.read_bytes()
    assert (
        sync.check_publication(json.loads(original), CLOSE.replace(hour=21), Source())[
            "indices"
        ]
        == 1
    )
    prices.clear()
    with pytest.raises(ValueError, match="指数日线不完整"):
        history.main()
    assert output.read_bytes() == original

"""P01 时点、复盘口径与整手成交的独立边界样例。"""
from datetime import datetime
import json
import pickle
import shlex
import sys

import pytest

from config import v7
from datahub import v7_pit
from engine import v7_members
from research.rebuild.p01_timing import cash_book, participation, verify_prefix
from scripts import sentiment_daily, v7_review


def test_default_and_weekly_match_on_windows_paths(tmp_path):
    cache = tmp_path / "cache dir" / "marketx_20220104_20261204.pkl"
    cmd = v7_review.replay_command("20261204", cache)
    assert cmd[cmd.index("--cache") + 1] == str(cache)
    assert "--prehistory-dir" in cmd and "--industry-etf-cache" in cmd
    for flag, value in {"--sector-source": "fine-pit", "--concept-members": "observed",
                        "--fine-proxies": "observed", "--warmup-mode": "live",
                        "--signal-cutoff": "20:00:00", "--avoid-open-rotation": "1"}.items():
        assert cmd.count(flag) == 1 and cmd[cmd.index(flag) + 1] == value
    assert "--prehistory-dir" not in v7_review.replay_command("20261211", tmp_path / "marketx_live.pkl")
    legacy = shlex.split(v7.as_command("c.pkl", "out.json", "20261204", legacy=True))
    assert "--signal-cutoff" not in legacy and legacy[legacy.index("--warmup-mode") + 1] == "legacy"


def test_no_reuse_of_legacy_output_or_changed_parameters(tmp_path):
    cache = tmp_path / "cache.pkl"
    end = "20261204"
    with pytest.raises(ValueError):
        v7_review.check_replay({"meta": {}}, cache, end)
    params = v7.as_backtest_args() | dict(start=v7.HISTORY_START, end=end, warmup_mode="live",
        sector_source="fine-pit", concept_members="observed", fine_proxies="observed",
        signal_cutoff="20:00:00", avoid_open_rotation=1)
    result = dict(last_date=end, meta=dict(cache=str(cache), params=params,
                                          observation_cutoff="20:00:00", rotation="wait_for_cash"))
    v7_review.check_replay(result, cache, end)
    params["pct_max"] = 9.5
    with pytest.raises(ValueError, match="pct_max"):
        v7_review.check_replay(result, cache, end)


@pytest.mark.parametrize("stamp,day", [
    ("2026-12-04T12:00:00Z", "20261204"),
    ("2026-12-04T20:00:00.000001+08:00", "20261205"),
    ("2026-12-04", "20261205"),
    ("2026-12-31T23:30:00", "20270101"),
])
def test_observation_cutoff(stamp, day):
    assert v7_pit.signal_day(stamp, "20:00:00") == day


def test_late_evidence_does_not_replace_earlier_snapshot(tmp_path):
    archive = tmp_path / "v7"
    for day, stamp, code in (("20261203", "19:00", "early"), ("20261204", "20:01", "late")):
        ts = f"2026-12-{day[-2:]}T{stamp}:00+08:00"
        v7_pit.freeze(archive / f"{day}.json", dict(observed_at=ts, concept_codes={"x": "X"},
            sources={"x": "ths_member"}, members={"x": [code]}))
        v7_pit.freeze(tmp_path / f"{day}.json", dict(observed_at=ts, effective=day, mapping={"s": code}))
    def snapshots(end):
        updates = v7_members.observed_updates({"x": {"code": "X"}}, archive, cutoff="20:00:00", through=end)
        proxies = v7_pit.proxy_history(tmp_path, end, cutoff="20:00:00")
        return updates, proxies
    members, etfs = snapshots("20261204")
    assert list(members) == list(etfs) == ["20261203"]
    members, etfs = snapshots("20261207")
    assert members["20261205"]["x"] == ["late"]
    assert etfs["20261205"]["mapping"]["s"] == "late"


def test_actual_capture_time_is_batch_completion(tmp_path):
    class Source:
        def ths_member(self, ts_code):
            return None
    path = v7_members.capture(Source(), {"A": {"code": "001"}}, datetime(2026, 12, 4, 19, 59),
                              tmp_path, fallback={"A": ["Z"]}, clock=lambda: datetime(2026, 12, 4, 20, 1))
    result = json.loads(path.read_bytes())
    assert v7_pit.signal_day(result["observed_at"], "20:00:00") == "20261205"


def test_prefix_detects_earlier_candidates_and_pending_sells():
    lot = dict(d="20241230", c="A", x="20250103", exit_signal_date="20250102", entry_px=6, sector="x")
    full = dict(trades=[lot], open_positions=[])
    short = dict(trades=[], open_positions=[dict(lot, exit_signal_date=None)])
    assert verify_prefix(full, short, [], [])["open"] == 1
    with pytest.raises(ValueError, match="候选"):
        verify_prefix(full, short, [("20241230", "A")], [])
    lot["exit_signal_date"] = "20241231"
    with pytest.raises(ValueError, match="待卖"):
        verify_prefix(full, short, [], [])


def test_opening_price_cannot_increase_reserved_lots():
    def replay(price):
        days = ["1", "2", "3"]
        market = {d: {"A": dict(open=price if d == "2" else 10, close=10)} for d in days}
        t = dict(d="2", x="3", c="A", entry_px=price, exit_px=10)
        return cash_book(dict(trades=[t], open_positions=[]), days, market, market)
    lower, higher = replay(9.5), replay(10.8)
    assert lower["book"][0]["shares"] == higher["book"][0]["shares"] == 3600
    assert lower["end_value"] > 40000 > higher["end_value"]
    with pytest.raises(ValueError, match="超出"):
        replay(10.95)


def test_volume_is_a_diagnostic_only():
    trade = dict(code="A", buy="1", open=5, sell="2", exit_open=6, shares=100)
    result = participation([trade], {"1": {"A": {"o": 5, "vol": 80}}}, lambda *_: 1)
    assert result["above_100pct"] == 1 and result["missing"] == 1


def test_bad_market_inputs_cannot_publish_artificial_score(tmp_path, monkeypatch):
    backup = tmp_path / "scores.pkl"
    backup.write_bytes(pickle.dumps({"20261203": 60}))
    cache = tmp_path / "data/backtest/cache/marketx_live.pkl"
    cache.parent.mkdir(parents=True)
    cache.write_bytes(pickle.dumps({"20261204": {"A": {"pct_chg": 10}}}))
    monkeypatch.setattr(sentiment_daily, "ROOT", tmp_path)
    monkeypatch.setattr(sentiment_daily, "SERIES", backup)
    monkeypatch.setattr(sentiment_daily, "OUT", tmp_path / "report.json")
    monkeypatch.setattr(sys, "argv", ["sentiment_daily.py"])
    assert sentiment_daily.main() != 0
    assert pickle.loads(backup.read_bytes()) == {"20261203": 60}
    assert not sentiment_daily.OUT.exists()


def test_direct_cli_defaults_include_all_profile_and_timing_rules():
    from research.rebuild.topdown_v9 import standard_cli_defaults
    for argv in ([], ["--end=20261204", "--cache", "c.pkl", "--out", "foo"]):
        defaults = standard_cli_defaults(argv, "c.pkl")
        assert defaults == v7.as_backtest_args() | v7.replay_defaults("c.pkl")
    assert not standard_cli_defaults(["--warmup-mode", "legacy"], "c.pkl")

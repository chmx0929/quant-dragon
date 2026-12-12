from datetime import datetime
import gzip
import json
import pickle

import numpy as np
import pytest

from datahub.v7_pit import industry_for_signal
from config import v7 as V7
from engine.v7_shadow_signals import shadow_signals
from scripts.pick_v7 import concept_members_for_signal, _stock_quote_panels
from scripts import v7_shadow_daily as daily


def test_full_pool_before_ranking_matches_strict_prior_window():
    candidates = [dict(code=str(i), sector="one", _rank=(32-i,)) for i in range(15)]
    history = {c["code"]: np.ones(56) for c in candidates}
    history["0"][-1] = np.nan
    history["1"] = np.arange(1., 56.)
    history["12"] = history["13"] = np.arange(1., 57.)
    candidates[13]["_rank"] = candidates[12]["_rank"]
    plan = shadow_signals("20261207", "20261204", candidates, history)
    control, trial = plan["groups"].values()
    assert control["candidate"]["code"] == "0" and control["eligible_count"] == 15
    assert trial["candidate"]["code"] == "12" and trial["eligible_count"] == 2
    assert plan["complete_pool"][12]["prior_ma"] == [53, 42.5, 28.5]
    assert plan["complete_pool"][0]["prior_ma"] == [None] * 3
    assert plan["complete_pool"][1]["prior_ma"] == [None] * 3
    assert "_rank" in candidates[0] and "_rank" not in control["candidate"]


def test_freeze_before_next_auction_and_preserve_record(tmp_path, monkeypatch):
    monkeypatch.setattr(daily.daily, "_pro", lambda: None)
    monkeypatch.setattr(daily.daily, "_trade_days", lambda *args: ["20261208"])
    plan = shadow_signals("20261207", "20261204", [], {})
    # 档案名必须取现行配置：写死 "train_net" 时，12-08 切到 p01_net 后每个交易日都会误报。
    plan["rule_profile"] = V7.RULE_PROFILE
    after = datetime(2026, 12, 8, 9, 15, tzinfo=daily.SHANGHAI)
    with pytest.raises(ValueError, match="错过"):
        daily.freeze(plan["date"], "market.pkl", plan, tmp_path, after)
    before = after.replace(hour=9, minute=14, second=59)
    archived = daily.freeze(plan["date"], "market.pkl", plan, tmp_path, before)
    assert daily.freeze(plan["date"], "updated.pkl", {}, tmp_path, after) == archived
    assert archived["observed_at"] == before.isoformat(timespec="seconds")


def test_freeze_rejects_plan_from_a_retired_profile(tmp_path, monkeypatch):
    """档案切换后，旧档名的信号必须被拒，且报错要指出现行档名（否则只能靠翻代码猜）。"""
    monkeypatch.setattr(daily.daily, "_pro", lambda: None)
    monkeypatch.setattr(daily.daily, "_trade_days", lambda *args: ["20261208"])
    plan = shadow_signals("20261207", "20261204", [], {})
    plan["rule_profile"] = "train_net" if V7.RULE_PROFILE != "train_net" else "p01_net"
    with pytest.raises(ValueError, match=V7.RULE_PROFILE):
        daily.freeze(plan["date"], "market.pkl", plan, tmp_path,
                     datetime(2026, 12, 8, 9, 0, tzinfo=daily.SHANGHAI))


def test_industry_lookup_uses_only_prior_dated_assignments(tmp_path):
    for day, sector in (("20261201", "a"), ("20261207", "b")):
        (tmp_path / f"{day}.json.gz").write_bytes(gzip.compress(json.dumps(
            {"assignments": {"code": sector}, "effective": day, "source": "daily"}).encode()))
    static = tmp_path / "static.pkl"
    static.write_bytes(pickle.dumps({"code": "z"}))
    def read(day, mode="dated"):
        return industry_for_signal(day, mode, directory=tmp_path, static_file=static, today="20261207")
    assert read("20261207")[0] == {"code": "b"}
    assert read("20261204")[0] == {"code": "a"}
    assert read("20261204")[1]["fallback"] == "prior_dated"
    assert read("20261130")[0] == {}
    missing, meta = industry_for_signal("20261130", directory=tmp_path, static_file=static, today="20261130")
    assert not missing and meta["fallback"] == "no_prior_assignment"
    assert read("20261130", "legacy-static")[0] == {"code": "z"}


def test_picker_excludes_suspended_price_in_otherwise_rising_56_session_window():
    days = list(range(57))
    market = {day: {"x": {"close": day + 1.0}} for day in days}
    candidates = [{"code": "x", "_rank": (1,)}]

    def trial():
        _, closes, _, _, _ = _stock_quote_panels(market, days, {"x": 0})
        plan = shadow_signals("target", "prior", candidates, {"x": closes[:-1, 0]})
        return plan["groups"]["stock_bull_7_28_56"]["eligible_count"]

    assert trial() == 1
    market[0]["x"]["trade_status"] = "停牌"
    assert trial() == 0
    del market[0]["x"]["trade_status"]
    market[55]["x"]["is_suspended"] = True
    assert trial() == 0


def test_concept_lookup_distinguishes_observed_from_legacy(tmp_path):
    from datahub.v7_pit import freeze
    catalog = {"x": {"code": "X.TI"}, "y": {"code": "Y.TI"}}
    directory = tmp_path / "v7"
    static = tmp_path / "members.pkl"
    static.write_bytes(pickle.dumps({"x": {"future"}}))
    freeze(directory / "20261207.json", {"observed_at": "2026-12-07T20:00:00+08:00",
           "concept_codes": {"x": "X.TI", "y": "Y.TI"}, "sources": {"x": "ths_member", "y": "static_members"},
           "members": {"x": ["current"], "y": ["unproven"]}})
    def lookup(day, mode):
        return concept_members_for_signal(day, mode, catalog, static_file=static, directory=directory)

    missing, meta = lookup("20261204", "dated")
    assert missing == {} and meta["source"] == "no_observed_members"
    assert lookup("20261204", "legacy-static")[0] == {"x": {"future"}}
    dated, meta = lookup("20261207", "dated")
    assert dated == {"x": ["current"]} and meta["effective"] == "20261207"
    assert lookup("20261208", "dated")[1]["membership_sha256"] == meta["membership_sha256"]
    assert lookup("20261207", "legacy-static")[0] == {"x": ["current"], "y": ["unproven"]}

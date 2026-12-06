"""Regression cases for the one-stock T+1 account and opening rotation."""
from types import SimpleNamespace
import json

import pandas as pd
import pytest

from engine import v7_members
from scripts import quant_v7, v7_fill, v7_reconcile
from scripts.v7_nav import build_nav


def fill(kind, date, shares, price, order):
    return SimpleNamespace(side=kind, date=date, shares=shares, price=price, code="000001.SZ",
                           fill_id=order, name="测试", reason="", note="", no_sync=False)


def test_partial_fill_t1_idempotent_and_reconciled(tmp_path, monkeypatch):
    ledger, pos = tmp_path / "fills", tmp_path / "pos"
    monkeypatch.setattr(v7_fill, "FILLS", ledger)
    monkeypatch.setattr(v7_fill, "POS", pos)
    assert v7_fill.cmd_add(fill("buy", "20261201", 300, 10, "a")) == 0
    assert v7_fill.cmd_add(fill("sell", "20261201", 100, 11, "b")) == 2
    assert v7_fill.cmd_add(fill("buy", "20261201", 300, 10, "a")) == 0
    assert v7_fill.cmd_add(fill("sell", "20261202", 100, 11, "c")) == 0
    assert v7_fill.cmd_add(fill("buy", "20261202", 100, 12, "d")) == 0
    state = v7_reconcile.reconcile(ledger, pos)
    assert state["status"] == "consistent"
    assert state["derived"][0]["shares"] == 300
    assert state["derived"][0]["entry"] == pytest.approx(32/3)
    assert v7_fill.cmd_add(fill("sell", "20261202", 300, 14, "e")) == 2
    assert v7_fill.cmd_add(fill("sell", "20261203", 300, 14, "f")) == 0
    result = v7_fill._round_trips(v7_fill._read(ledger))
    assert len(result) == 1 and result[0]["shares"] == 400
    assert result[0]["ret_pct"] == pytest.approx((5300/4200-1)*100)


def test_account_distinguishes_hold_rotation_and_unknown():
    picks = {"candidates": [{"code": "B", "gain_since_low": 0}]}
    def planned(action):
        return quant_v7.entry_plan(picks, {"status": "ok", "positions": [{"code":"A","action":action}]}, {})
    assert planned("sell")["buy_code"] == "B"
    assert planned("sell")["mode"] == "rotate"
    assert planned("nodata")["buy_code"] is None
    assert planned("hold")["mode"] == "full"
    assert quant_v7.entry_plan(picks, {"status":"empty"}, {"status":"failed"})["mode"] == "unverified"


def test_mark_to_market_with_rotation_and_open_position():
    data = {"1":{"A":{"close":10}}, "2":{"A":{"close":12}}, "3":{"B":{"close":9}}}
    trades = [{"d":"1","x":"3","c":"A","entry_px":10,"exit_px":11,"ret":10}]
    lots = [{"c":"B","d":"3","entry_px":10,"mark_date":"3","mark_px":9}]
    nav = build_nav(trades, data, open_positions=lots, cost_pct=1, start="1", end="3")
    assert nav["cum_pct"] == -1
    assert nav["net_cum_pct"] == round((.99 * .99**1.5 - 1)*100, 2)
    assert nav["mdd_realized_pct"] == 0
    assert nav["mdd_net_nav_pct"] > nav["mdd_nav_pct"]


def test_member_snapshot_available_only_after_observation(tmp_path):
    from datetime import datetime
    class Source:
        def ths_member(self, ts_code):
            return pd.DataFrame({"con_code": ["A", "B"]}) if ts_code == "1" else pd.DataFrame()
    date = datetime(2026, 12, 6, 20)
    path = v7_members.capture(Source(), {"行业":{"code":"1"}, "主题":{"code":"2"}}, date,
                              tmp_path, fallback={"主题":["C"]})
    assert json.loads(path.read_text(encoding="utf8"))["sources"]["主题"] == "static_members"
    dates = v7_members.available(tmp_path)
    assert v7_members.as_of("20261204", dates) is None
    assert v7_members.read(v7_members.as_of("20261207", dates), tmp_path)["行业"] == ["A","B"]


def test_manual_position_is_preserved_until_backfilled(tmp_path, monkeypatch):
    ledger, pos = tmp_path / "fills", tmp_path / "pos"
    monkeypatch.setattr(v7_fill, "FILLS", ledger)
    monkeypatch.setattr(v7_fill, "POS", pos)
    original = {"positions": [{"code": "000001.SZ", "shares": 100, "entry": 10,
                               "entry_date": "20261130"}]}
    pos.write_text(json.dumps(original), encoding="utf8")
    assert v7_fill.cmd_add(fill("buy", "20261201", 100, 12, "new")) == 2
    assert not ledger.exists() and json.loads(pos.read_text(encoding="utf8")) == original
    backfill = fill("buy", "20261130", 100, 10, "original")
    backfill.no_sync = True
    assert v7_fill.cmd_add(backfill) == 0
    assert v7_fill.cmd_add(fill("buy", "20261201", 100, 12, "new")) == 0
    assert v7_reconcile.reconcile(ledger, pos)["derived"][0]["shares"] == 200


def test_report_cost_keeps_exact_fee_and_historical_overrides():
    from config.fees import report_roundtrip_pct, round_trip_pct
    exact = round_trip_pct(1_000_000, "600000.SH")
    assert report_roundtrip_pct({"cost_all_in_pct": round(exact, 4)}) == exact
    assert report_roundtrip_pct({"cost_all_in_pct": .2}) == .2
    assert report_roundtrip_pct({"cost_all_in_pct_exact": 0, "cost_all_in_pct": .2}) == 0

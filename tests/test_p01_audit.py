"""四项目共享行情、P01 风控与表格隔离回归，测试不访问外部服务。"""
import json
import pickle
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from config import v7
from config.fees import buy_cash, sell_cash
from datahub import minute_io
from engine import v7_kill_switch as risk
from engine.v7_execution import high_open_blocked, match_exit_orders
from engine.v7_exit import ExitState, decide
from engine.v7_ledger import replay_fills
from engine.v7_universe import daily_scores, entry_blocks
from research.rebuild.exit_risk_factorial import risk_flags
from research.rebuild.topdown_v9 import _HoldingRules
from scripts import backfill_minutes, feishu_merged, feishu_projects, quant_v7, rebuild_tail30_cache


def test_minute_adjustment_uses_day_first_factors_and_latest_revision(tmp_path, monkeypatch):
    code = "600001.SH"
    monkeypatch.setattr(minute_io, "MIN_DIR", tmp_path)
    monkeypatch.setattr(minute_io, "ADJ", tmp_path / "adj.pkl")
    bars = pd.DataFrame(dict(trade_time=["2026-01-06 10:00", "2026-01-05 10:00", "2026-01-05 10:00"],
                             close=[6, 12, 10], amount=[2, 3, 4]))
    bars.to_parquet(tmp_path / "600001_SH.parquet")
    minute_io.ADJ.write_bytes(pickle.dumps({"20260105": {code: 1}, "20260106": {code: 2}}))
    result = minute_io.load_bars(code, adjust=True)
    assert result.close.tolist() == [5, 6] and result.amount.tolist() == [4, 2]
    minute_io.ADJ.write_bytes(pickle.dumps({"20260106": {code: 2}}))
    with pytest.raises(ValueError, match="20260105"):
        minute_io.load_bars(code, adjust=True)


def test_minute_update_is_atomic_and_correctable(tmp_path, monkeypatch):
    path = tmp_path / "600001_SH.parquet"
    initial = pd.DataFrame(dict(trade_time=["2026-01-05 10:00:00"], close=[10]))
    initial.to_parquet(path)
    updated = backfill_minutes.merge_minutes(path, initial.assign(close=11))
    assert updated.close.tolist() == [11]
    saved = path.read_bytes()

    def interrupted(df, destination, **kwargs):
        Path(destination).write_bytes(b"PAR1")
        raise OSError("disk")

    monkeypatch.setattr(pd.DataFrame, "to_parquet", interrupted)
    with pytest.raises(OSError):
        backfill_minutes.merge_minutes(path, initial)
    assert saved == path.read_bytes()


def test_tail_requires_complete_close_and_ignores_next_day_and_duplicate():
    times = pd.date_range("2026-01-05 09:30", "2026-01-05 15:00", freq="min")
    bars = pd.DataFrame(dict(trade_time=times, close=100.0))
    bars.loc[len(bars) - 1, "close"] = 101
    extra = pd.DataFrame(dict(trade_time=[pd.Timestamp("2026-01-06 09:30")], close=[200]))
    assert minute_io.tail30_return(pd.concat([bars.iloc[::-1], extra]), "20260105") == pytest.approx(1)
    assert minute_io.tail30_return(bars.iloc[:-1], "20260105") is None
    assert minute_io.tail30_return(pd.concat([bars.iloc[:-2], bars.tail(1), bars.tail(1)]), "20260105") is None


def test_recheck_evicts_stale_tail_but_preserves_concurrent_update(tmp_path):
    path = tmp_path / "tail.pkl"
    rebuild_tail30_cache.update_cache(path, {"stale": 1, "refreshed": 3})
    rebuild_tail30_cache.update_cache(path, {}, invalid={"stale": 1, "refreshed": 2})
    assert pickle.loads(path.read_bytes()) == {"refreshed": 3}


def test_entry_blocks_fail_closed_only_when_enabled(tmp_path):
    path = tmp_path / "sent.pkl"
    path.write_bytes(pickle.dumps({"20260105": 40, "20260106": np.nan, "20260107": "坏值"}))
    assert daily_scores(path) == {"20260105": 40}
    assert entry_blocks(None, None, sent_min=40, min_limit_up=50) == (True, True)
    assert entry_blocks(np.nan, np.nan, sent_min=40, min_limit_up=50) == (True, True)
    assert entry_blocks(40, 50, sent_min=40, min_limit_up=50) == (False, False)
    assert entry_blocks(None, None, sent_min=-1, min_limit_up=0) == (False, False)


def test_open_orders_use_actual_tick_and_previously_confirmed_signal():
    assert high_open_blocked(10.95 * .7, 10 * .7, 9.5, .7)
    assert not high_open_blocked(10.95 * .7, 10.01 * .7, 9.5, .7)
    assert high_open_blocked(10, np.nan, 9.5)
    lot = {"date": "20260105", "exit_signal_date": "20260106"}
    for day in ["20260105", "20260106"]:
        assert match_exit_orders([lot], day, lambda _: 10) == ([lot], [])
    assert match_exit_orders([lot], "20260107", lambda _: 10) == ([], [(lot, 10)])


@pytest.mark.parametrize("close,hit", [(95, True), (95.0001, False), (94.99, True)])
def test_drawdown_boundary_is_identical_for_live_and_both_replays(close, hit):
    values = np.array([100., close])
    flags = dict(risk_flags(values, 100, np.bool_(False)))
    assert bool(flags["trail_give", 5][-1]) == hit
    assert ("trail_give" in _HoldingRules(5, 3)(values, 100, False)) == hit
    decision = decide(ExitState(close=close, peak_drawdown_pct=(close / 100 - 1) * 100))
    assert ("trail_give" in decision["exit_rules"]) == hit


def test_risk_includes_initial_loss_and_window_start():
    assert risk.metrics_from_rets([-40])["account_dd"] == pytest.approx(40)
    rets = [10, -20] + [0] * (v7.KILL_L2_WINDOW - 1)
    assert risk.metrics_from_rets(rets)["window_now_dd"] == pytest.approx(20)


def test_partial_fills_are_one_cycle_and_future_nav_is_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(risk, "NAV", tmp_path / "nav.json")
    risk.NAV.write_text(json.dumps(dict(days=["20260105"], net_nav=[1.1])))
    records = [dict(code="600001.SH", date=d, price=px, shares=qty, side=side) for d, px, qty, side in (
        ("20260105", 10, 200, "buy"), ("20260106", 9, 100, "sell"), ("20260107", 8, 100, "sell"))]
    fills = tmp_path / "fills.jsonl"
    fills.write_text("\n".join(map(json.dumps, records)))
    first = risk.evaluate(fills_path=fills, positions_path=tmp_path / "absent", as_of="20260106")
    assert first["metrics"]["n"] == 0 and first["basis"] == "realized_only"
    complete = risk.evaluate(fills_path=fills, positions_path=tmp_path / "absent", as_of="20260107")
    assert complete["metrics"]["n"] == 1
    assert 15 < complete["metrics"]["account_dd"] < 17


@pytest.mark.parametrize("sold_px,close,block", [(10, 5, False), (5, 10, True)])
def test_partial_sale_values_cash_and_remainder_as_of_day(tmp_path, monkeypatch, sold_px, close, block):
    monkeypatch.setattr(risk, "NAV", tmp_path / "nav.json")
    code = "600001.SH"
    records = [dict(code=code, date=d, price=px, shares=qty, side=side) for d, px, qty, side in (
        ("20260105", 10, 1000, "buy"), ("20260106", sold_px, 900, "sell"), ("20260107", 4, 100, "sell"))]
    # 对账、成交登记使用默认返回值。它们只需要余股 FIFO 成本。
    positions, closed, errors = replay_fills(records[:2])
    assert positions == [dict(code=code, name="", entry_date="20260105", shares=100, entry=10)]
    assert not closed and not errors
    fills = tmp_path / "fills.jsonl"
    fills.write_text("\n".join(map(json.dumps, records)))
    snapshot = tmp_path / "latest.json"
    snapshot.write_text('{"positions":[]}')
    result = risk.evaluate(fills_path=fills, positions_path=snapshot, as_of="20260106",
                           mkt={"20260106": {code: {"close": close}}})
    expected = 100 * (1 - (sell_cash(sold_px * 900, code) + close * 100) / buy_cash(10000, code))
    assert result["basis"] == "realized_plus_open"
    assert result["metrics"]["account_dd"] == pytest.approx(expected)
    assert result["block_new"] is block
    assert result["metrics"]["n"] == result["metrics"]["loss_streak"] == 0
    complete = risk.evaluate(fills_path=fills, positions_path=snapshot, as_of="20260107", mkt={})
    final_return = (sell_cash(sold_px * 900, code) + sell_cash(400, code)) / buy_cash(10000, code)
    assert complete["metrics"]["n"] == complete["metrics"]["loss_streak"] == 1
    assert complete["metrics"]["account_dd"] == pytest.approx(100 * (1 - final_return))


def test_partial_cycle_multiple_costs_and_stale_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(risk, "NAV", tmp_path / "nav.json")
    code = "000001.SZ"
    rows = [dict(code=code, date=d, price=px, shares=qty, side=side) for d, px, qty, side in (
        ("20260105", 12, 200, "buy"), ("20260106", 10, 200, "buy"),
        ("20260107", 9, 100, "sell"), ("20260108", 8, 200, "sell"))]
    fills = tmp_path / "fills.jsonl"
    fills.write_text("\n".join(map(json.dumps, rows)))
    snapshot = tmp_path / "stale.json"
    snapshot.write_text(json.dumps(dict(positions=[dict(code=code, shares=400, entry=11)])))
    kwargs = dict(fills_path=fills, positions_path=snapshot, as_of="20260108")
    mkt = {"20260108": {code: {"close": 7}}}
    result = risk.evaluate(**kwargs, mkt=mkt)
    entry_cash = buy_cash(2400, code) + buy_cash(2000, code)
    value = sell_cash(900, code) + sell_cash(1600, code) + 700
    assert result["metrics"]["account_dd"] == pytest.approx(100 * (1 - value / entry_cash))
    assert risk.evaluate(**kwargs, mkt={"20260107": mkt["20260108"]})["basis"] == "realized_only"
    risk.NAV.write_text(json.dumps(dict(days=["20260108", "20260109"], net_nav=[.85, .4])))
    with_nav = risk.evaluate(**kwargs, mkt=mkt)
    assert with_nav["basis"] == "daily_net_nav"
    assert with_nav["metrics"]["account_dd"] == pytest.approx(15)


def test_first_open_loss_can_block_new_orders(tmp_path, monkeypatch):
    monkeypatch.setattr(risk, "NAV", tmp_path / "nav.json")
    positions = tmp_path / "positions.json"
    positions.write_text(json.dumps(dict(positions=[dict(code="600001.SH", shares=100, entry=10)])))
    result = risk.evaluate(fills_path=tmp_path / "absent", positions_path=positions, as_of="20260106",
                           mkt={"20260106": {"600001.SH": {"close": 6}}})
    assert result["level"] == "L1" and result["block_new"]


def test_push_never_orders_disabled_liquidation():
    rec = dict(date="20261211", params=v7.as_backtest_args(), candidates=[
        dict(code="600001.SH", type="B", pct=7, amt_yi=2, gain_since_low=.1, sector="测试")])
    exits = dict(status="ok", market={"ok": False, "close": 90, "ma7": 100}, positions=[])
    body, _ = quant_v7.build_push(rec, {}, "20261211", exit_res=exits)
    assert "不触发清仓" in body and "全部清仓" not in body
    assert "板块失守 MA5/20/60" in body and "板块连续" not in body and "持有满 3" in body


def test_routing_ignores_notes_and_does_not_default_missing_sheet_to_p01(monkeypatch):
    monkeypatch.delenv("FEISHU_PROJECT", raising=False)
    assert feishu_projects.project(["sync", "--task", "盘中主题", "--note", "P01/回马枪"]) == "theme"
    assert feishu_projects.project(["sync", "--task=板块追踪"]) == "blogger"
    assert feishu_projects.project(["hmq.py"]) == "huimaqiang"
    monkeypatch.setattr(feishu_projects, "load", lambda: {"p01": {"spreadsheet_token": "one"}})
    with pytest.raises(ValueError):
        feishu_projects.token("theme")
    monkeypatch.setattr(feishu_projects, "load", lambda: {
        k: {"spreadsheet_token": "one"} for k in ["p01", "theme"]})
    with pytest.raises(ValueError):
        feishu_projects.token("theme")


def test_sheet_refresh_uses_one_request(monkeypatch):
    calls = []
    monkeypatch.setattr(feishu_merged, "api", lambda *args: calls.append(args) or {"code": 0})
    assert feishu_merged.write("x", "sheet", "test", [["新值"]], ncol=2, nrow=2)
    assert len(calls) == 1
    assert calls[0][-1]["valueRange"]["values"] == [["新值", ""], ["", ""]]

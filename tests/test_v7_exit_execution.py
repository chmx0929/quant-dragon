import json
import pickle

import pytest

from engine.v7_execution import has_entry_capacity, match_exit_orders, sell_price, trade_price
from engine.v7_exit import ExitState, decide, prior_stock_ma, quote_price
from scripts import exit_v7
from scripts.export_backtest_detail import exit_diagnostics


def test_pending_sale_keeps_position_until_an_eligible_fill():
    position = {"date": "20261130", "sector": "A", "exit_signal_date": "20261130"}
    remaining = [position]
    for day, price in [("20261130", 8), ("20261201", None), ("20261202", None)]:
        remaining, fills = match_exit_orders(remaining, day, lambda p: price)
        assert not fills and not has_entry_capacity(remaining, "B", 1, 1)
    remaining, fills = match_exit_orders(remaining, "20261203", lambda p: 7.8)
    assert fills == [(position, 7.8)] and has_entry_capacity(remaining, "B", 1, 1)


def test_limit_price_uses_raw_tick_then_adjusts_to_quote_basis():
    # 10.05 x 90% = 9.045，跌停价按分四舍五入为 9.05。
    args = dict(code="600000.SH", date="20261204", scale=0.8)
    assert sell_price({"open": 9.05 * 0.8, "pre_close": 10.05 * 0.8}, **args) is None
    assert sell_price({"open": 9.06 * 0.8, "pre_close": 10.05 * 0.8}, **args) == pytest.approx(9.06 * 0.8)
    assert sell_price(None, **args) is None
    assert sell_price({"open": 7.2, "down_limit": 9.0}, **args) is None
    assert sell_price({"open": 7.2, "no_price_limit": True}, **args) == 7.2
    assert sell_price({"open": 7.2, "is_suspended": True, "no_price_limit": True}, **args) is None
    # 0.44 涨停舍入后为 0.48，涨幅 9.09%，单看 9.5% 追高线会误买。
    assert trade_price({"open": .48, "pre_close": .44}, side="buy",
                       code="600000.SH", date="20261204") is None


def test_market_exit_stores_all_concurrent_rules(monkeypatch):
    from config import v7
    monkeypatch.setattr(v7, "DISABLE_SELL_RULES", "stock_break")
    state = ExitState(close=9, ma7=10, ma_valid=7, stock_exit_ma=9.5, stock_exit_ma_period=5,
                      market_ok=False, market_close=99,
                      market_ma7=100, sec_ret=-.03, sent_score=100)
    decision = decide(state)
    assert decision["rule"] == "market_break"
    assert decision["exit_rules"] == ["market_break", "stock_break_ma5", "sector_drop"]


def test_replacement_ma_uses_valid_prior_prices_and_is_independent_of_ma7(monkeypatch):
    from config import v7
    quotes = [{"close": 1000}, {}, {"close": 11}, {"close": 90, "is_suspended": True},
              {"close": float("inf")}, {"close": 9}]
    prices = list(map(quote_price, quotes))
    assert prior_stock_ma(prices, 5) == 10.0
    assert prior_stock_ma(prices[:4], 5) is None
    assert prior_stock_ma([None] * 5, 5) is None
    state = ExitState(close=10, stock_exit_ma=10, stock_exit_ma_period=5, ma7=100, ma_valid=7)
    assert decide(state)["exit_rules"] == []
    state.close = 9
    assert decide(state)["exit_rules"] == ["stock_break_ma5"]
    state.market_ok, state.sent_score = True, 99
    assert decide(state)["rule"] == "sentiment_hold"
    state.market_ok = None
    assert decide(state)["rule"] == "stock_break_ma5"
    monkeypatch.setattr(v7, "DISABLE_SELL_RULES", "")
    assert decide(state)["exit_rules"] == ["stock_break", "stock_break_ma5"]
    state.stock_exit_ma_period = 7
    assert decide(state)["exit_rules"] == ["stock_break"]
    state.close = None
    assert decide(state)["exit_rules"] == []


def test_exit_diagnostics_measure_gap_separately_from_delayed_fill():
    days = [str(n) for n in range(8)]
    index = {day: i for i, day in enumerate(days)}
    market = {day: {"A": {"open": 10, "close": 10}} for day in days}
    market["1"]["A"]["open"] = 9
    market["3"]["A"]["close"] = 9.24
    market["5"] = {}
    t = {"c": "A", "x": "2", "exit_signal_date": "0", "exit_px": 8.8,
         "exit_rules": ["stock_dump", "sector_drop"]}
    d = exit_diagnostics(t, market, days, index)
    assert (d["gap"], d["fill_move"], d["forward1"]) == pytest.approx((-10, -12, 5))
    assert d["forward3"] is None
    assert d["forward5"] == pytest.approx((10 / 8.8 - 1) * 100)


def test_close_judge_queues_on_entry_date_and_keeps_order_after_rebound(tmp_path, monkeypatch):
    days = [f"202611{k:02d}" for k in range(2, 13)]
    code = "600000.SH"
    cache = tmp_path / "quotes.pkl"
    rows = {}
    for d in days:
        close = 9 if d == days[-3] else 10
        rows[d] = {code: {"close": close, "amount": 1000, "low": close, "pct_chg": 0}}
    cache.write_bytes(pickle.dumps(rows))
    empty = tmp_path / "empty.pkl"
    empty.write_bytes(pickle.dumps({}))
    monkeypatch.setattr(exit_v7, "ROOT", tmp_path)
    monkeypatch.setattr(exit_v7, "IND", empty)
    monkeypatch.setattr(exit_v7, "ETF_PKL", empty)
    monkeypatch.setattr("engine.v7_index.load_sse", lambda days, **kw: ([5] * len(days), [], {}))
    lot = {"code": code, "entry_date": days[-3], "entry": 10, "shares": 100}
    hit = exit_v7.judge(days[-3], [lot], cache, False)
    rec = hit["positions"][0]
    assert rec["action"] == "sell" and rec["t1_locked"]
    assert rec["exit_signal_date"] == days[-3] and rec["exit_rules"] == ["stock_break_ma5"]
    assert (rec["stock_exit_ma_period"], rec["stock_exit_ma"]) == (5, 10.0)
    assert hit["rules"]["stock_break_ma7"] is False
    assert rec["pct"] == 0
    rebound = exit_v7.judge(days[-2], [lot], cache, False, previous_exit=hit)
    assert rebound["positions"][0]["exit_signal_date"] == days[-3]
    new_lot = dict(lot, entry_date=days[-1])
    assert exit_v7.judge(days[-1], [new_lot], cache, False, rebound)["n_sell"] == 0
    rows[days[-2]] = {}
    cache.write_bytes(pickle.dumps(rows))
    assert exit_v7.judge(days[-2], [lot], cache, False, hit)["n_sell"] == 1


def test_snapshot_replay_never_reads_future_or_rolls_back_latest(tmp_path):
    archive, latest = tmp_path / "history", tmp_path / "latest.json"
    options = dict(archive_dir=archive, latest=latest)
    for d in ("20261202", "20261204", "20261203"):
        exit_v7.save_exit_result({"date": d, "status": "empty", "positions": []}, **options)
    assert exit_v7.load_previous_exit("20261204", **options)["date"] == "20261203"
    assert exit_v7.load_previous_exit("20261201", **options) is None
    assert json.loads(latest.read_text())["date"] == "20261204"


def test_intraday_ma5_includes_yesterdays_close_without_reusing_its_quote(tmp_path, monkeypatch):
    from datetime import datetime, timedelta
    import sys
    from scripts import check_sell_v7 as preview
    from scripts import intraday_sell_1445 as afternoon

    today = datetime.now().date()
    day = today.strftime("%Y%m%d")
    days = [(today - timedelta(days=k)).strftime("%Y%m%d") for k in range(10, 0, -1)]
    codes = ["600001.SH", "600002.SH", "600003.SH", "600004.SH"]
    positions = [{"code": code, "entry_date": day, "entry": 10} for code in codes]
    pos_file = tmp_path / "positions.json"
    pos_file.write_text(json.dumps({"positions": positions}), encoding="utf8")
    monkeypatch.setattr(preview, "ROOT", tmp_path)
    monkeypatch.setattr(preview, "OUT", tmp_path / "sell.json")
    monkeypatch.setattr(preview, "POS_FILE", pos_file)
    market = {d: {code: {"close": 12 if d == days[-1] else 10, "amount": 1000} for code in codes}
              for d in days}
    for path, content in [("data/backtest/cache/marketx_live.pkl", market),
                          ("research/selection_lab/industry_map.pkl", {}),
                          ("data/etf/industry_etf.pkl", {})]:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(pickle.dumps(content))
    quotes = {codes[0]: {"quote_ts": day + "110000", "price": 10.2, "pre_close": 12, "vol": 1},
              codes[1]: {"quote_ts": days[-1] + "150000", "price": 5, "vol": 1},
              codes[2]: {"quote_ts": day + "110000", "price": 5, "vol": 0},
              codes[3]: {"quote_ts": day + "110000", "price": 9, "pre_close": 9.6, "vol": 1}}
    monkeypatch.setattr("datahub.realtime.fetch_quotes", lambda codes: (quotes, 0))
    monkeypatch.setattr("scripts.exit_v7.load_previous_exit", lambda day: None)
    monkeypatch.setattr("engine.v7_index.load_sse", lambda days: ([100] * len(days), [], {}))
    from config import roles_online
    monkeypatch.setattr(roles_online, "active", lambda as_of: False)
    assert preview.main() == 0
    result = json.loads(preview.OUT.read_text(encoding="utf8"))
    assert result["date"] == day and len(result["sells"]) == 1
    row = result["sells"][0]
    assert row["code"] == codes[0] and row["t1_locked"]
    assert row["stock_exit_ma"] == pytest.approx(10.4)
    assert row["exit_rules"] == ["stock_break_ma5"]
    monkeypatch.setattr(afternoon, "ROOT", tmp_path)
    monkeypatch.setattr(afternoon, "CACHE", tmp_path / "data/backtest/cache/marketx_live.pkl")
    monkeypatch.setattr(afternoon, "ETF_PKL", tmp_path / "data/etf/industry_etf.pkl")
    monkeypatch.setattr(afternoon, "IND", tmp_path / "research/selection_lab/industry_map.pkl")
    output = tmp_path / "afternoon.json"
    monkeypatch.setattr(sys, "argv", ["scan", "--no-push", "--positions", str(pos_file), "--out", str(output)])
    assert afternoon.main() == 0
    early = json.loads(output.read_text(encoding="utf8"))
    assert early["sells"] == [codes[0]]
    assert early["positions"][0]["t1_locked"]
    assert early["positions"][0]["exit_rules"] == ["stock_break_ma5"]


def test_intraday_sector_keeps_ma7_and_counts_one_observation_per_date():
    from scripts.check_sell_v7 import intraday_sector_inputs
    prior = [f"202612{n:02}" for n in range(1, 10)]
    day = "20261210"
    # ★ 2026-12-08（D3′）：MA7/走弱改走「pct 复利序列」后，fixture 的 close 与 pct 必须自洽。
    #   旧 fixture 让收盘从 10 跳到 12 而 pct 记 0 —— 这种数据在真实行情里不存在，
    #   过去正是因为「用原始收盘算 MA7」才没暴露。现在第 9 日给 +20%，与 close 10→12 一致。
    etf = {"dates": prior + [day], "close": [10] * 8 + [12, 11],
           "pct": [0] * 8 + [20.0] + [-8.33],
           "amount": [100] * 10}
    live = {"price": 11, "pre_close": 12, "amount_wan": 1}
    change, weak, dump = intraday_sector_inputs(etf, live, day)
    assert change == pytest.approx(11 / 12 - 1) and weak == 0 and not dump
    assert intraday_sector_inputs(etf, None, "20261211") == (None, 0, False)


def test_position_display_uses_the_same_lot_not_just_the_stock(tmp_path, monkeypatch):
    from scripts import feishu_position_sync as sheet
    monkeypatch.setattr(sheet, "ROOT", tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    record = {"code": "600000.SH", "entry_date": "20261130", "action": "sell"}
    (reports / "exit_v7.json").write_text(json.dumps({"positions": [record]}), encoding="utf8")
    lookup, _ = sheet._exit_map()
    assert sheet.status_of(lookup[("600000.SH", "20261130")]).startswith("卖出")
    assert "尚无" in sheet.status_of(lookup.get(("600000.SH", "20261202")))

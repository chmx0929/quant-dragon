"""主观研究的合成行情验收。所有测试均不读取个人账户或全市场数据。"""
import json
from pathlib import Path
import pickle

import pytest

from config.fees import buy_cash, sell_cash
from research.subjective import __main__ as cli
from research.subjective import market as loader
from research.subjective.backtest import simulate
from research.subjective.market import Market
from research.subjective.rules import metric, validate


D = ["20260105", "20260106", "20260107", "20260108", "20260109", "20260112"]
A, B = "600009.SH", "000002.SZ"


def market():
    quote = dict(open=10, high=11, low=9, close=10, pre_close=10, amount=200000)
    return Market(
        D,
        {d: {c: quote.copy() for c in (A, B)} for d in D},
        {d: {A: 1, B: 1} for d in D},
        {"through": D[-1], "stocks": {c: ("主板", "20180101", "") for c in (A, B)},
         "names": {c: [("20180101", "", "示例")] for c in (A, B)}},
        {}, lambda c, d: (11.0, 9.0),
    )


def idea(**opts):
    return dict(id="trial", hypothesis="验收", start=D[0], end=D[-1], capital=10000,
                signals=[dict(date=D[0], code=A)], hold_days=1) | opts


@pytest.mark.parametrize("change", [
    {"end": "20270101"}, {"hold_days": 0}, {"hold_days": True},
    {"id": "../live"}, {"id": "x/y"}, {"capital": -100}, {"hold_day": 3},
    {"start": "20260230"}, {"signals": [{"date": D[0], "code": "300001.SZ"}]},
    {"signals": [{"date": D[0], "code": A, "exit_date": D[0]}]},
    {"signals": [{"date": D[0], "code": A}] * 2}, {"codes": "all"},
    {"entry_all": [["return_pct_-1", ">", 0]]}, {"entry_all": [["pnl_pct", "<", -2]]},
    {"entry_all": [["pct", ">", float("nan")]]}, {"entry_all": [["pct", "==", 0]]},
    {"entry_all": [["__import__('os')", ">", 0]]}, {"entry_all": [["ma_gap_pct_251", ">", 0]]},
])
def test_reject_malformed_and_unobservable_ideas(change):
    with pytest.raises(ValueError):
        validate(idea(**change))


def test_examples_validate_and_duplicates_are_an_error():
    path = Path(cli.__file__).parent / "examples"
    assert [validate(json.loads((path / file).read_text(encoding="utf8")))
            for file in ("manual.json", "screen.json")] == [0, 5]
    with pytest.raises(ValueError, match="重复"):
        json.loads('{"id": 1, "id": 2}', object_pairs_hook=cli.unique_fields)


def test_entry_exit_are_next_open_and_charged_with_cash_and_lot_constraints():
    m = market()
    m.raw[D[2]][A]["open"] = 10.4
    out = simulate(idea(), m)
    lot, = out["trades"]
    assert lot["entry"] == D[1] and lot["exit"] == D[2] and lot["shares"] == 900
    assert lot["paid"] == buy_cash(9000, A)
    assert lot["received"] == sell_cash(9360, A)
    ending = 10000 - lot["paid"] + lot["received"]
    assert out["daily"][-1]["equity"] == pytest.approx(ending)
    assert out["periods"]["all"]["net_pct"] == pytest.approx((ending / 10000 - 1) * 100)


def test_limit_down_then_suspension_then_missing_bounds_keeps_single_position():
    m = market()
    m.raw[D[2]][A]["open"] = 9
    m.stops[D[3], A] = ["09:30-10:00"]
    m.bounds = lambda c, day: None if day == D[4] else (11, 9)
    signals = [dict(date=D[0], code=A), dict(date=D[3], code=B)]
    out = simulate(idea(signals=signals), m)
    assert [o["status"] for o in out["orders"]] == ["filled", "blocked", "suspended", "no_limits", "filled"]
    assert out["trades"][0]["exit"] == D[-1]
    assert out["counters"]["occupied"] == 1


def test_no_fill_after_cancelled_buy_or_fallback_to_second_choice():
    m = market()
    m.raw[D[1]][A]["open"] = 11
    signals = [dict(date=D[0], code=c) for c in (A, B)]
    out = simulate(idea(signals=signals), m)
    assert not out["trades"] and not out["open_position"]
    assert out["counters"] == {"buy_blocked": 1}
    m.raw[D[1]][A]["open"] = 10.3
    assert simulate(idea(max_gap_pct=3), m)["counters"]["buy_gap_or_reference"] == 1


def test_open_price_cannot_change_reserved_volume():
    m = market()
    m.raw[D[1]][A]["open"] = 9.10
    lower = simulate(idea(capital=40000), m)
    m.raw[D[1]][A]["open"] = 10.99
    upper = simulate(idea(capital=40000), m)
    reservation = lower["orders"][0]["reservation"]
    assert reservation == upper["orders"][0]["reservation"]
    assert reservation == dict(limit_price=10.99, shares=3600, reserved_cash=buy_cash(10.99 * 3600, A))
    assert lower["trades"][0]["shares"] == upper["trades"][0]["shares"] == 3600
    assert lower["trades"][0]["paid"] < upper["trades"][0]["paid"] <= 40000
    m.raw[D[1]][A]["open"] = 9.10
    assert simulate(idea(capital=1000), m)["counters"] == {"buy_cash": 1}


def test_preopen_reservation_gap_bound_missing_reference_and_missing_limits():
    m = market()
    m.raw[D[1]][A].update(pre_close=10.01, open=10.31)
    spec = idea(capital=40000, max_gap_pct=3)
    filled = simulate(spec, m)
    reservation = filled["orders"][0]["reservation"]
    assert reservation["limit_price"] == 10.31 and reservation["shares"] == 3800
    m.raw[D[1]][A]["open"] = 10.32
    blocked = simulate(spec, m)
    assert blocked["orders"][0]["reservation"] == reservation
    assert blocked["counters"] == {"buy_gap_or_reference": 1}
    del m.raw[D[1]][A]["pre_close"]
    assert simulate(spec, m)["orders"][0]["reservation"] is None
    m.bounds = lambda c, d: None
    assert simulate(idea(), m)["counters"] == {"buy_no_limits": 1}


@pytest.mark.parametrize("st_day,reason", [(0, "signal_ineligible"), (1, "buy_entry_ineligible")])
def test_historical_name_used_both_days(st_day, reason):
    m = market()
    m.master["names"][A] = [(D[st_day], D[st_day], "*ST示例"), ("20180101", "", "正常")]
    assert simulate(idea(), m)["counters"][reason] == 1


def test_adjustment_split_cash_and_no_cross_period_reset():
    m = market()
    m.raw[D[2]][A].update(open=5, close=5, pre_close=5)
    m.factors[D[2]][A] = 2
    m.bounds = lambda c, day: (5.5, 4.5) if day == D[2] else (11, 9)
    out = simulate(idea(split=D[2]), m)
    assert out["trades"][0]["received"] == sell_cash(9000, A)
    assert out["periods"]["early"]["closed"] == 0 and out["periods"]["late"]["closed"] == 1
    terms = {k: 1 + v["net_pct"] / 100 for k, v in out["periods"].items()}
    assert terms["all"] == pytest.approx(terms["early"] * terms["late"])
    assert metric("ma_gap_pct_2", m, 2, A) == 0
    assert metric("return_pct_2", m, 2, A) == 0
    assert metric("breakout_pct_2", m, 2, A) == pytest.approx(100 * (10 / 11 - 1))
    assert metric("return_pct_3", m, 2, A) is None


def test_screen_uses_only_current_and_prior_bars_for_ranking():
    m = market()
    m.raw[D[1]][A]["amount"] *= 2
    m.raw[D[1]][B]["amount"] *= 3
    spec = idea(codes="all", rank=["amount_ratio_1", "desc"], entry_all=[["amount_ratio_1", ">", 1]])
    del spec["signals"]
    original = simulate(spec, m)
    assert original["orders"][0]["code"] == B
    m.raw[D[2]][B].update(high=15, close=3, amount=1)
    m.raw[D[-1]][A]["close"] = 50
    assert simulate(spec, m)["orders"][0] == original["orders"][0]


def test_manual_exit_stop_and_ending_open_position():
    m = market()
    signals = [dict(date=D[0], code=A, exit_date=D[2])]
    out = simulate(idea(hold_days=10, signals=signals), m)
    assert out["trades"][0]["exit"] == D[3]
    m.raw[D[1]][A]["close"] = 9.5
    stop = simulate(idea(hold_days=10, signals=signals, exit_any=[["drawdown_pct", "<=", -5]]), m)
    assert stop["trades"][0]["exit"] == D[2]
    carry = simulate(idea(end=D[1]), m)
    assert not carry["trades"] and carry["open_position"]["pending_exit"]
    assert carry["periods"]["all"]["win_pct"] is None and carry["periods"]["all"]["net_pct"] < 0


def test_offline_output_isolated_unique_and_reproducible(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "load_market", lambda spec: market())
    default = cli.run(idea())
    extra = cli.run(idea(), explore=True)
    assert default.parent == tmp_path / "reports/subjective"
    assert extra.parent == tmp_path / "artifacts/subjective"
    assert (default / "result.json").read_bytes() == (extra / "result.json").read_bytes()
    assert json.loads((default / "idea.json").read_text(encoding="utf8")) == idea()
    assert cli.run(idea()) != default


def test_local_cache_warmup_and_supplementary_limits(tmp_path, monkeypatch):
    source = market()
    base = tmp_path / "data"
    limits = base / "limit"
    supplement = base / "theme_intraday/limits"
    master = base / "master.pkl"
    monkeypatch.setattr(loader, "ROOT", tmp_path)
    monkeypatch.setattr(loader, "DATA", base)
    monkeypatch.setattr(loader, "SUPPLEMENT", supplement)
    monkeypatch.setattr(loader.v7_limits, "CACHE", limits)
    monkeypatch.setattr(loader.v7_universe, "CACHE", master)

    def dump(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pickle.dumps(data))

    dump(master, source.master)
    dump(base / "index/sse_daily.pkl", dict.fromkeys(D))
    raw = base / f"backtest/cache/marketx_raw_{D[0]}_{D[-1]}.pkl"
    dump(raw, source.raw)
    dump(base / "adj/adj_factor.pkl", source.factors)
    dump(limits / f"suspensions_{D[0]}_{D[3]}.pkl", {})
    dump(supplement / f"stops_{D[4]}.pkl", {(D[4], A): [""]})
    dump(supplement / f"stops_{D[5]}.pkl", {})
    dump(supplement / f"limits_{D[3]}.pkl", {A: (11, 9)})
    dump(limits / f"{A}_{D[0]}_{D[-1]}.pkl", {D[-1]: (11, 9)})
    spec = idea(start=D[2], signals=[dict(date=D[2], code=A)], entry_all=[["return_pct_1", ">=", 0]])
    local = loader.load_market(spec)
    assert local.days == D[1:] and set(local.raw[D[2]]) == {A}
    out = simulate(spec, local)
    assert [order["status"] for order in out["orders"]] == ["filled", "suspended", "filled"]
    assert out["daily"][0]["date"] == D[2]
    assert f"data/theme_intraday/limits/limits_{D[3]}.pkl" in out["sources"]
    dump(raw, {d: q for d, q in source.raw.items() if d > D[2]})
    with pytest.raises(ValueError, match="缺少回测起始交易日"):
        loader.load_market(spec)


def test_missing_quotes_are_disclosed_without_inventing_fills():
    source = market()
    del source.factors[D[1]][A]
    out = simulate(idea(), source)
    assert out["counters"] == {"buy_no_factor": 1}
    assert not out["trades"] and not out["open_position"]
    source = market()
    source.raw[D[1]][A].pop("close")
    source.raw[D[2]][A].pop("open")
    out = simulate(idea(), source)
    assert out["counters"] == {"carried_mark": 1, "sell_no_open": 1}
    assert out["trades"][0]["exit"] == D[3]

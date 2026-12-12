"""微博旧语料的独立买点试验。全部使用合成数据。"""

import pytest

from config.fees import round_trip_pct
from research.blogger import entry_timing as sim


CODE = "600000.SH"
DAYS = ["20260929", "20260930", "20261009", "20261012"]


class Limits:
    def __init__(self):
        self.stops = {}
        self.bounds = (11, 9)

    def get(self, day, code):
        return self.bounds


def bars():
    data = {f"09:{m}": {"close": 10.0, "vol": 100, "amount": 1000} for m in range(30, 46)}
    data["09:30"].update(open=10, close=10.01)
    data["09:45"]["close"] = 10.2
    data["09:47"] = {"open": 10.3, "vol": 1}
    return data


def test_deduplicate_check_names_and_main_board_both_days():
    master = {
        "stocks": {CODE: ("主板", "20000101", "")},
        "names": {CODE: [("20261009", "", "ST某某"), ("20000101", "20261008", "公司甲")]},
    }
    first = {"date": DAYS[0], "personal": True, "full": CODE, "text": "公司甲"}
    posts = [first, dict(first, text="600000"), dict(first, text="26000003"),
             dict(first, personal=False), dict(first, date=DAYS[1]), dict(first, date=DAYS[2])]
    signals, counts = sim.signal_keys(posts, DAYS, master)
    assert signals == {(DAYS[1], CODE): 2}
    assert counts["duplicates"] == counts["unverified"] == 1


def test_limit_order_does_not_assume_fill_at_flat_open():
    for price, expected in ((10, None), (9.99, 9.99), (10.01, None)):
        fills, _ = sim.enter(DAYS[1], CODE, {"open": price, "pre_close": 10}, {}, Limits())
        assert fills["low"][0] == expected
        assert fills["open"][0] == price
        assert fills["wait"][1] == "no_minute"


def test_vwap_uses_only_observed_bars_and_waits_before_entry():
    m = bars()
    m["09:46"] = {"close": 99, "vol": 1e6, "amount": 99e6}
    result = sim.observe(m, 10)
    assert result == {"entry_price": 10.3, "vwap": 10, "close": 10.2, "confirmed": True}
    m["09:30"].update(vol=10000, amount=105000)
    assert not sim.observe(m, 10)["confirmed"]
    del m["09:41"]
    assert sim.observe(m, 10) is None


def test_float32_price_tie_and_mismatched_open():
    m = bars()
    m["09:45"]["close"] = 10.0000001
    assert sim.observe(m, 10)["confirmed"] is False
    m["09:30"]["open"] = 10.05
    assert sim.observe(m, 10) is None


def test_approximation_uses_integer_half_up_limit():
    venue = sim.LegacyLimits({DAYS[0]: {CODE: {"pre_close": 10.05}}})
    assert venue.get(DAYS[0], CODE) == (11.06, 9.05)
    assert sim.match(DAYS[0], CODE, 11.06, "buy", venue) == (None, "limit")


def test_halt_limit_and_missing_bounds_do_not_fill():
    venue = Limits()
    venue.stops[DAYS[0], CODE] = ["09:46-10:30"]
    fills, _ = sim.enter(DAYS[0], CODE, {"open": 10, "pre_close": 10}, bars(), venue)
    assert fills["open"] == (10, "filled")
    assert fills["wait"] == fills["confirm"] == (None, "halt")
    assert sim.match(DAYS[1], CODE, 11, "buy", venue) == (None, "limit")
    venue.bounds = None
    assert sim.match(DAYS[1], CODE, 10, "sell", venue) == (None, "no_bounds")


def test_same_day_sale_forbidden_down_limit_deferred_and_cross_split_purged():
    raw = {d: {CODE: {"open": px}} for d, px in zip(DAYS, [10, 9, 9.2, 10])}
    exit_day, price, attempts = sim.exit_order(DAYS[0], CODE, DAYS, raw, Limits())
    assert (exit_day, price, attempts) == (DAYS[2], 9.2, [[DAYS[1], "limit"]])
    rows = list(sim.events({(DAYS[0], CODE): 1}, DAYS, raw, {}, Limits(), {}))
    assert rows[0]["status"] == "purged" and "net_pct" not in rows[0]


def test_factor_change_and_pending_marks_stay_separate_from_wins():
    factors = {DAYS[2]: {CODE: 1}, DAYS[3]: {CODE: 2}}
    cost = round_trip_pct(100_000, CODE)
    assert sim.net_return(DAYS[2], CODE, 10, DAYS[3], 5, factors) == pytest.approx(-cost)
    raw = {DAYS[3]: {CODE: {"open": 10, "close": 10.5}}}
    rows = list(sim.events({(DAYS[3], CODE): 1}, DAYS, raw, factors, Limits(), {}))
    s = sim.summarize(rows[:1])
    assert s["n"] == 0 and s["win_pct"] is None
    assert s["with_pending_mark_pct"] == pytest.approx(5 - cost)


def test_day_weighting_and_removal_of_best_day():
    rows = [{"status": "closed", "entry": day, "net_pct": r, "deferred": []}
            for day, r in [(DAYS[0], -1), (DAYS[1], 3), (DAYS[1], 5)]]
    s = sim.summarize(rows)
    assert s["mean_pct"] == pytest.approx(7 / 3)
    assert s["daily_pct"] == 1.5 and s["drop_best_day_pct"] == -1


def test_qualification_requires_both_periods_and_both_controls_for_confirmation():
    baseline = dict(n=30, days=10, win_pct=40, mean_pct=0.1, drop_best_day_pct=0.1)
    higher = dict(baseline, win_pct=50, mean_pct=0.2)
    groups = {period: dict(open=baseline, wait=baseline, confirm=higher, low=higher)
              for period in ("early", "late")}
    assert sim.qualifies(groups, "confirm")
    groups["early"]["wait"] = higher
    assert not sim.qualifies(groups, "confirm")
    assert sim.qualifies(groups, "low")
    groups["late"]["low"] = dict(higher, drop_best_day_pct=0)
    assert not sim.qualifies(groups, "low")


def test_official_supplement_is_limited_to_missing_days():
    from research.blogger.complete_limits import missing, validated_limits
    from types import SimpleNamespace

    rows = [{"code": CODE, "entry": DAYS[0], "status": "no_bounds"},
            {"code": CODE, "entry": DAYS[0], "status": "closed",
             "deferred": [(DAYS[1], "no_bounds"), (DAYS[2], "halt")]}]
    assert missing(rows) == {CODE: set(DAYS[:2])}
    with pytest.raises(ValueError):
        missing([dict(rows[0], code="../other")])
    record = dict(ts_code=CODE, trade_date=DAYS[0], up_limit=11, down_limit=9)
    assert validated_limits(CODE, [SimpleNamespace(**record)]) == {DAYS[0]: [11, 9]}
    for bad in ({"ts_code": "600001.SH"}, {"up_limit": 8}, {"trade_date": "20270101"}):
        with pytest.raises(ValueError):
            validated_limits(CODE, [SimpleNamespace(**(record | bad))])
    with pytest.raises(ValueError, match="冲突"):
        validated_limits(CODE, [SimpleNamespace(**record), SimpleNamespace(**(record | {"up_limit": 10}))])

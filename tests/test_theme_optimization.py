"""盘中主题 VWAP 下限的离线时点、去重和统计核验。"""

from types import SimpleNamespace

import pytest

from research.theme_intraday.scripts import optimize_touch_vwap as opt


def test_vwap_uses_open_to_signal_only_and_includes_equality():
    bars = [
        [570, 10, 10, 100, 1000],
        [571, 10, 10, 0, 0],
        [572, 9, 9.5, 100, 900],
        [573, 12, 12, 10000, 120000],
    ]
    assert opt.vwap_test(bars, "09:32") == dict(
        signal_close=9.5, vwap=9.5, accepted=True
    )
    bars[2][2] = 9.49
    assert not opt.vwap_test(bars, "09:32")["accepted"]
    with pytest.raises(ValueError, match="连续分钟"):
        opt.vwap_test([bars[0], *bars[2:]], "09:32")
    with pytest.raises(ValueError, match="连续分钟"):
        opt.vwap_test(bars, "09:31")
    bars[2][2] = 9.55
    with pytest.raises(ValueError, match="上界"):
        opt.vwap_test(bars, "09:32")


def test_baseline_deduplicates_before_screening_and_validates_the_clock():
    x = dict(
        date="20261120",
        confirmed="20261118",
        observed="20261119",
        strategy="touch",
        code="X",
        front="Y",
        entry_time="10:02",
        theme="B",
        exit_date="20261123",
        ret=-0.01,
    )
    first = [dict(x, membership=m) for m in opt.v7.MODES]
    later = [dict(r, entry_time="10:04", theme="A", ret=0.02) for r in first]
    src = {
        "through": opt.END,
        "from": "20220104",
        "cost": opt.v7.COST,
        "details": later + first,
        "variants": {f"{r['membership']}|touch": opt.v7.stats([r]) for r in first},
    }
    assert opt.baseline(src) == first
    with pytest.raises(ValueError, match="封存"):
        opt.baseline(dict(src, through="20270101"))
    with pytest.raises(ValueError, match="费用"):
        opt.baseline(dict(src, cost=0.37))
    first[0]["observed"] = x["date"]
    with pytest.raises(ValueError, match="成员"):
        opt.baseline(src)


def test_replay_rejects_changed_fill_and_recomputes_settlement(monkeypatch):
    day, exit_day = "20250102", "20250103"
    market = SimpleNamespace(
        master={},
        days=[day, exit_day],
        index={day: 0, exit_day: 1},
        raw={exit_day: {"X": {"open": 5.1}}},
        factors={day: {"X": 1}, exit_day: {"X": 2}},
    )
    monkeypatch.setattr(opt, "market_for", lambda rows: market)
    monkeypatch.setattr(opt.v7, "eligible", lambda *a: True)
    monkeypatch.setattr(
        opt.v7,
        "Bounds",
        lambda days: SimpleNamespace(
            halts={}, get=lambda c, d: (11, 9) if d == day else (5.5, 4.5), end=exit_day
        ),
    )
    bars = [[t, 10, 10, 100, 1000] for t in range(570, 602)]
    monkeypatch.setattr(
        opt.v7,
        "minute_days",
        lambda c, days: {day: bars if c == "X" else [[595, 11, 11, 1, 11]]},
    )
    row = dict(
        date=day,
        front="Y",
        code="X",
        front_time="09:55",
        signal_time="10:00",
        entry_time="10:01",
        entry=10,
        exit_date=exit_day,
        exit_price=5.1,
        delayed_days=0,
        ret=0.02 - opt.v7.COST,
    )
    (result,) = opt.replay([row])
    assert result["accepted"] and result["ret"] == pytest.approx(0.0163)
    with pytest.raises(ValueError, match="成交"):
        list(opt.replay([dict(row, entry_time="10:00")]))
    with pytest.raises(ValueError, match="复权"):
        list(opt.replay([dict(row, ret=0.02)]))


def test_day_resampling_preserves_paired_orders_and_weights():
    rows = [
        {"date": "20240102", "ret": -0.1, "accepted": False},
        {"date": "20240102", "ret": 0.1, "accepted": True},
    ]
    result = opt.day_bootstrap(rows, count=5)
    assert result["win_delta_pp"] == [50, 50]
    assert result["mean_delta_pp"] == [10, 10]
    rows.append({"date": "20250102", "ret": 0.3, "accepted": True})
    assert opt.summary(rows)["day_equal_mean"] == 15
    assert opt.summary(rows)["mean"] == 10
    assert opt.summary(rows)["extra_cost_20bp"]["mean"] == 9.8


def test_all_preregistered_conditions_are_required():
    sample = [
        dict(date=d, ret=r, accepted=r != -0.1)
        for d in ("20240102", "20250102")
        for r in ([0.01] * 30 + [-0.1])
    ]
    assert all(opt.decisions(sample).values())
    sample[0]["ret"] = -0.58
    checks = opt.decisions(sample)
    assert checks["higher_mean"] and checks["higher_win"]
    assert not checks["positive_trimmed_mean"]
    assert not opt.decisions(sample[1:])["at_least_60"]
    assert not opt.decisions(sample[:31])["late_mean_improves"]

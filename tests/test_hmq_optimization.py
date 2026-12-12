"""H01 缩量区间对照。离线小样本覆盖阈值、快照时点、排仓和评分。"""

import pandas as pd
import pytest

from config import fees, huimaqiang as H
from research.huimaqiang import volume_band as experiment
from scripts import huimaqiang_scan as scan


def test_amount_band_endpoints():
    for amount, name in (
        (400.0, "baseline"),
        (400.001, "moderate"),
        (800.0, "moderate"),
    ):
        assert experiment.band({"snap_amount_k": amount, "amountD": 1200}) == name
    for amount in (0, float("nan"), 801):
        with pytest.raises(ValueError):
            experiment.band({"snap_amount_k": amount, "amountD": 1200})


def test_union_uses_1450_snapshot_and_does_not_change_baseline(monkeypatch):
    # 仅替换私有回放的分钟读取，对同一条实际信号验证基准拒绝、对照通过。
    d = scan.Data.__new__(scan.Data)
    code = "600001.SH"
    d.days = list(pd.bdate_range("2026-12-01", "2026-12-11").strftime("%Y%m%d"))
    d.di = {day: i for i, day in enumerate(d.days)}
    board, today = d.days[-3], d.days[-1]
    d.master = {
        "through": today,
        "stocks": {code: ("主板", "20000101", "")},
        "names": {code: [("20000101", "", "样本股份")]},
    }
    d.ind = {c: "样本行业" for c in (code, "600002.SH", "600003.SH")}
    d.lim = {day: [] for day in d.days}
    d._up, d._sec_cnt = {}, {}
    d.lim[board] = [
        {
            "ts_code": c,
            "name": "样本股份",
            "limit": "U",
            "first_time": "093000",
            "turnover_ratio": 10,
            "open_times": 0,
        }
        for c in d.ind
    ]
    d.m = {day: {code: {"pre_close": 11, "low": 10, "close": 11}} for day in d.days}
    d.m[board][code].update(open=10, high=11, amount=462)
    d.m[today][code].update(amount=1e12, close=9, low=9)
    frame = pd.DataFrame(
        {"low": 10, "amount": 1000.0, "close": 10.7}, index=experiment.model.TICKS
    )
    frame.loc["14:51":, ["low", "amount"]] = (9, 1e12)
    monkeypatch.setattr(experiment, "START", today)
    private = experiment.research_scanner()
    private.read_minutes = lambda _code, _days: {today: frame}
    monkeypatch.setattr(experiment, "research_scanner", lambda: private)
    hits, _ = experiment.scan_union(d)
    assert len(hits) == 1 and experiment.band(hits[0]) == "moderate"
    assert hits[0]["snap_amount_k"] == 231
    assert H.VOL_SHRINK_RATIO == 1 / 3 and scan.H is H
    base, k = next(scan.candidates(d, today))
    assert scan.signal(d, base, k, today, scan.snapshot(frame))[1] == "累计成交额过高"


def test_cross_period_position_blocks_duplicate_entry_and_is_counted_once():
    def hit(day):
        return {
            "entry_date": day,
            "code": "600001.SH",
            "board_date": day,
            "sector_up": 3,
            "turnover": 10,
        }

    def fill(h):
        return dict(h, exit_date="20250103", exit_px=10.1, basis=10, ret=0.63)

    result = experiment.run_arm(
        [hit("20241230"), hit("20250102"), hit("20250103")], fill
    )
    assert result["cross_split"] == result["full"]["closed"] == 1
    assert result["before"]["closed"] == result["after"]["closed"] == 0
    assert result["skips"] == {"occupied_or_used": 2}
    assert result["drop_best_three"] is None
    assert not all(experiment.checks(result, result).values())


def test_stress_reprices_only_slippage_and_excludes_pending_position():
    rows = []
    code = "000001.SZ"
    fee = fees.round_trip_pct(H.INITIAL_CAPITAL, code) / 100
    for px in (11, 10.2, 9, 12):
        rows.append(
            {
                "code": code,
                "exit_date": "20261210",
                "exit_px": px,
                "basis": 10,
                "ret": 100 * (px / 10 * (1 - fee) - 1),
            }
        )
    result = experiment.stress([*rows, {"exit_date": None}])
    assert result["gross"]["mean_pct"] == pytest.approx(5.5)
    assert result["drop_best_three"]["net_pct"] == pytest.approx(rows[2]["ret"])
    expected = 100 * (
        sum(row["exit_px"] for row in rows) / 40 * (1 - fee - 2 * fees.SLIPPAGE) - 1
    )
    assert result["double_slippage"]["closed"] == 4
    assert result["double_slippage"]["mean_pct"] == pytest.approx(expected)


def test_pass_requires_both_profitable_periods_and_nonworse_negative_drawdown():
    ref = dict(closed=6, net_pct=-20, win_pct=20, realized_mdd_pct=-21)
    alt = dict(closed=15, net_pct=10, win_pct=60, realized_mdd_pct=-15)
    baseline = dict(full=ref, before=ref, after=ref)
    moderate = dict(full=dict(alt, closed=30), before=alt, after=alt)
    assert all(experiment.checks(baseline, moderate).values())
    assert not all(
        experiment.checks(
            baseline, dict(moderate, before=dict(alt, net_pct=0))
        ).values()
    )
    assert not all(
        experiment.checks(
            baseline, dict(moderate, after=dict(alt, win_pct=20))
        ).values()
    )
    moderate["full"]["realized_mdd_pct"] = -22
    assert not all(experiment.checks(baseline, moderate).values())

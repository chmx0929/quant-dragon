"""同成本对照的起始日、已平仓分母和数据拒绝条件。"""

import csv
import json

import pytest

from research.concept_roles import compare as audit


def test_interval_includes_first_day_change_and_initial_peak():
    assert audit._metrics([0.8, 1.2, 0.9], 0) == pytest.approx((-10, 25))
    assert audit._metrics([1.1, 0.88, 1.21], 1) == pytest.approx((10, 20))
    with pytest.raises(ValueError):
        audit._metrics([1, float("nan")], 0)


def test_minute_only_uses_observed_members(tmp_path):
    path = tmp_path / "minute.json"
    data = {"n": 3, "mean": -2.5, "win": 33.33, "unresolved": 1}
    path.write_text(
        json.dumps(
            {
                "from": "20261201",
                "through": "20261210",
                "variants": {
                    "observed|touch": data,
                    "observed|confirm": data,
                    "correlation|touch": {"n": 100},
                    "static|touch": {"n": 900},
                },
            }
        ),
        encoding="utf8",
    )
    events = audit.observed(path)["events"]
    assert events == {"touch": data, "confirm": data}


@pytest.mark.parametrize("defect", ["days", "duplicate", "fee", "nav", "wins", None])
def test_equity_and_trade_summary_must_agree(tmp_path, monkeypatch, defect):
    monkeypatch.setattr(audit, "CASES", {"sample": "合成测试"})
    from datetime import date, timedelta

    days = [
        (date(2022, 1, 4) + timedelta(days=i)).strftime("%Y%m%d") for i in range(1145)
    ]
    days += [
        (date(2026, 9, 23) + timedelta(days=i)).strftime("%Y%m%d") for i in range(46)
    ] + ["20261204"]
    if defect == "days":
        days[1] = days[0]
    with (tmp_path / "net_nav.csv").open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(["date", "sample"])
        for i, day in enumerate(days):
            writer.writerow(
                [day, 1 if i < 1145 else (0.95 if defect == "nav" else 0.9)]
            )
    with (tmp_path / "same_period.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as f:
        writer = csv.writer(f)
        writer.writerow(
            "case from_day to_day sessions cost_pct n wins win ret dd carry_in open_end".split()
        )
        for _ in range(2 if defect == "duplicate" else 1):
            writer.writerow(
                [
                    "sample",
                    days[-47],
                    days[-1],
                    47,
                    0 if defect == "fee" else audit.COST_PCT,
                    2,
                    3 if defect == "wins" else 1,
                    50,
                    -10,
                    10,
                    1,
                    0,
                ]
            )
    if defect:
        with pytest.raises(ValueError):
            audit.compare("last47", tmp_path)
    else:
        item = audit.compare("last47", tmp_path)["accounts"][0]
        assert item["win_pct"] == 50 and item["carry_in"] == 1
        assert item["return_pct"] == pytest.approx(-10)
        assert item["drawdown_pct"] == pytest.approx(10)

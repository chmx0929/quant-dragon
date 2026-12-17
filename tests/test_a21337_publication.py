"""Read-only checks for the shipped evidence, independent of market data and services."""

from __future__ import annotations

from hashlib import sha256

import numpy as np
import pytest

from config import a21337 as cfg
from online.a21337.model import session_sum
from research.a21337.validation import lockdown, verify_records as audit


def test_release_from_shipped_records():
    summary = audit.verify()
    assert summary["profile"] == cfg.RULE_PROFILE
    assert summary["paths"] == 12
    # Restarts overlap. These count table rows, not independent observations.
    assert summary["order_rows"] == 1008
    assert summary["closed_rows"] == 950
    assert summary["unique_instructions"] == 435
    assert summary["simulated_days"] == 456


@pytest.mark.parametrize(
    ("area", "field", "value"),
    [
        ("handoff_drill", "synthetic_days", 2),
        ("handoff_drill", "no_live_writes", False),
        ("book_drill", "dispatches", 62),
        ("book_drill", "idempotent_retries", 1823),
        ("book_drill", "won", 24),
        ("book_drill", "maximum_daily_error", 0.001),
        ("book_drill", "real_feishu_writes", 1),
        ("book_drill", "daily_sha", "00" * 32),
    ],
)
def test_isolated_drill_must_agree_with_ledger(monkeypatch, area, field, value):
    read = audit.read

    def substitute(name):
        data = read(name)
        if name == "cross_checks.json":
            item = data["clocks"][area]
            assert field in item and item[field] != value
            item[field] = value
        return data

    monkeypatch.setattr(audit, "read", substitute)
    with pytest.raises(ValueError, match="Inconsistent release evidence"):
        audit.verify()


def test_unaltered_review_documents(tmp_path, monkeypatch):
    monkeypatch.setattr(audit, "ROOT", tmp_path)
    path = tmp_path / "modified.csv"
    path.write_bytes(b"original")
    audit.check_hash(path, sha256(b"original").hexdigest())
    path.write_bytes(b"mutated")
    with pytest.raises(ValueError, match="modified.csv"):
        audit.check_hash(path, sha256(b"original").hexdigest())


def test_research_clocks_and_fresh_ledgers():
    checks = audit.read("cross_checks.json")
    timing = checks["clocks"]
    runs = timing["prefixes"]
    assert sum(r["prefixes"] for r in runs) == 7734
    assert all(
        r["account_rows"] == r["prefixes"] * (r["prefixes"] + 1) // 2 for r in runs
    )
    assert timing["formation"]["days"] == 83
    assert timing["formation"]["perturbed"] > 0
    rank = timing["rank_roundtrip"]
    assert rank["fingerprint"] == cfg.FINGERPRINT
    assert rank["compared"] == 2 * rank["days"] == 2384
    assert rank["max_delta"] < 1e-12
    coverage = audit.read("order_sources.json")["coverage"]
    periods = [checks[group] for group in ("2011_2016", "2017_2026")]
    assert sum(row["fresh"]["orders"] for row in periods) == coverage["inputs"]
    assert sum(row["fresh"]["bought"] for row in periods) == coverage["bought"]
    ledger = [x for row in periods for x in row["decimal"].values()]
    assert len(ledger) == 12
    assert all(
        row["fresh"]["wrong_bars"] == row["fresh"]["unlocks"] == 0 for row in periods
    )
    assert max(x["error"] for x in ledger) < 1e-10


def test_frozen_candidate_was_rejected_at_the_registered_threshold():
    decisions = audit.read("decisions.json")
    test = decisions["challenger"]
    assert not test["outcome"]["passed"]
    assert not test["outcome"]["checks"]["max_drawdown"]
    assert test["total"]["dd"] > decisions["frozen"]["review"]["max_drawdown"]
    assert test["unequal"] == 0
    assert decisions["incumbent"]["selection"]["selected"] == "fixed_5000"


@pytest.mark.parametrize("sealed", [0, 1, 2, 3, 5, 10])
def test_stress_uses_current_exit_logic(sealed):
    case = next(r for r in audit.read("lockdown.json") if r["sealed"] == sealed)
    assert lockdown.stress(sealed) == case
    bars = case["rows"]
    assert len(bars) == sealed + 2
    assert all(bar["high"] == bar["floor"] for bar in bars[1:-1])
    assert bars[-1]["high"] > bars[-1]["floor"]
    assert case["exit_fen"] == bars[-1]["floor"]


def test_today_amount_is_invariant_to_missing_and_future_symbols():
    rng = np.random.default_rng(123)
    actual = rng.lognormal(17, 4, size=(11, 595))
    valid = rng.random(actual.shape) > 0.12
    amounts = session_sum(actual, valid)
    expected = np.array([x[v].sum() for x, v in zip(actual, valid, strict=True)])
    np.testing.assert_array_equal(amounts, expected)
    # A missing column in any location must not change accumulation order, even
    # on a trading day exactly at the market-volume threshold.
    for i in (0, 16, actual.shape[1]):
        altered = np.insert(actual, i, np.nan, axis=1)
        observed = np.insert(valid, i, False, axis=1)
        np.testing.assert_array_equal(session_sum(altered, observed), expected)


def test_within_pool_control_never_uses_another_day_or_an_ineligible_stock():
    from research.a21337.validation.draws import select

    names = np.array([8, 2, 15, 3, 4], dtype=np.int16)
    raw = select("20241010", names, 500)
    np.testing.assert_array_equal(raw, select("20241010", names, 500))
    assert not np.array_equal(raw, select("20241011", names, 500))
    assert set(raw[5:505]) == set(names)
    assert set(raw[505:]) == {8, 2}
    assert (select("20241010", names[:1]) == names[0]).all()


def test_random_comparison_control_matches_the_frozen_portfolios():
    from research.a21337.validation.tables import rows, take

    draws = rows("pool_draws.csv")
    ranks = rows("pool_ranks.csv")
    annual = rows("annual.csv")
    assert len(draws) == 32 and len(ranks) == 80
    for item in draws:
        assert item["pool"] in ("pair", "all") and int(item["trials"]) == 4096
        for metric in ("rate", "gain", "dd"):
            assert (
                float(item[metric + "_p05"])
                <= float(item[metric + "_median"])
                <= float(item[metric + "_p95"])
            )
            assert (
                0
                <= float(item["joint_at_least"])
                <= float(item[metric + "_at_least"])
                <= 1
            )
        key = {k: item[k] for k in ("mode", "start", "end")}
        fixed = take(ranks, rank="fixed", **key)
        assert fixed["opportunities"] == item["opportunities"]
        if item["end"] in {"20261204", "20161230"}:
            reference = take(
                annual, variant=item["mode"], window=item["start"], period="total"
            )
            for field in ("w", "n", "gain", "dd", "rate"):
                assert float(fixed[field]) == pytest.approx(
                    float(reference[field]), abs=1e-9
                )


@pytest.mark.parametrize("n,block", [(21, 4), (20, 4), (9, 9), (15, 1)])
def test_centered_joint_resampling_preserves_market_co_movement(n, block):
    from research.a21337.validation.draws import centered_blocks

    x = np.arange(n, dtype=float) / 100
    returns = np.column_stack([x, x + 0.5, x * -2.0, np.ones(n)])
    actual = centered_blocks(returns, block, 133, 123)
    full, tail = divmod(n, block)
    starts = np.random.default_rng(123).integers(0, n, (133, full + int(tail > 0)))
    idx = ((starts[:, :, None] + np.arange(block)) % n).reshape(133, -1)[:, :n]
    expected = (returns - returns.mean(axis=0))[idx].sum(axis=1)
    np.testing.assert_allclose(actual, expected, rtol=1.0e-12, atol=1.0e-12)
    np.testing.assert_allclose(actual[:, 0], actual[:, 1], atol=1.0e-12)
    np.testing.assert_allclose(actual[:, 0] * -2, actual[:, 2], atol=1.0e-12)
    assert np.all(actual[:, 3] == 0)


def test_corrected_signals_agree_in_each_era_and_keep_history_warnings():
    proof = audit.read("cross_checks.json")
    clocks = proof["clocks"]
    early = clocks["final_early"]
    middle = proof["2017_2026"]["restored_clock"]
    recent = clocks["rank_roundtrip"]
    assert [(x["begin"], x["end"]) for x in (early, middle, recent)] == [
        ("20110104", "20161230"),
        ("20170103", "20211231"),
        ("20220104", "20261204"),
    ]
    for era in (early, middle, recent):
        assert era["fingerprint"] == cfg.FINGERPRINT
        assert era["compared"] == 2 * era["days"]
        assert era["max_delta"] < 1.0e-8
    for era in (early, middle):
        assert not era["failures"] and not era["failed_signals"]
        counts = era["totals"]
        for key in (
            "funnel_1277",
            "funnel_2903",
            "pick_1277",
            "pick_2903",
            "score_1277",
            "score_2903",
            "gate_difference",
            "signal_change",
            "valid_difference",
            "missing",
        ):
            assert counts[key] == 0
    assert early["totals"]["missing_date"] == 724
    assert early["totals"]["no_quote"] == 3142
    assert early["totals"]["coverage"] == early["days"]
    assert middle["totals"]["coverage"] == 160
    assert (
        recent["eligible"] + early["totals"]["eligible"] + middle["totals"]["eligible"]
        == 8028211
    )
    assert sum(x["compared"] for x in (early, middle, recent)) == 7734
    assert sum(x["prefixes"] for x in clocks["prefixes"]) == 7734
    assert sum(x["account_rows"] for x in clocks["prefixes"]) == 7932912
    effect = clocks["early_effect"]
    assert len(effect["changes"]) == 1
    assert effect["changes"][0]["day"] == "20111013"
    assert set(effect["ledgers"]) == {"matched", "direct_only"}
    for ledger in effect["ledgers"].values():
        assert ledger["held_at_changes"] == ["600576.SH"]
        assert ledger["initial_nav"] == ledger["final_nav"]
        assert ledger["days"] == early["days"] and ledger["orders"] == 68


def test_family_resampling_reconciles_to_the_reported_investable_reference():
    from math import log1p

    from research.a21337.validation.tables import rows, take

    experiments = rows("multiple_tests.csv")
    reference = rows("benchmark.csv")
    totals = rows("annual.csv")
    assert len(experiments) == 48
    covered = set()
    for x in experiments:
        args = dict(variant=x["mode"], window=x["start"], through=x["end"])
        portfolio = take(totals, period="total", **args)
        half = take(reference, benchmark="H00300.CSI", initial_share="0.5", **args)
        assert portfolio["trading_days"] == x["days"] == half["days"]
        assert x["base"] in ("cash", "half_index")
        assert int(x["paths"]) == 2001 and int(x["replicates"]) == 4000
        assert int(x["block"]) in (20, 60)
        excess = log1p(float(portfolio["gain"]))
        if x["base"] == "half_index":
            excess -= log1p(float(half["total"]))
        assert float(x["log_gap"]) == pytest.approx(excess, abs=5e-11)
        assert float(x["max_log_gap"]) >= float(x["log_gap"])
        assert 0 <= int(x["fixed_hits"]) <= int(x["family_hits"]) <= 4000
        assert 0 <= int(x["best_hits"]) <= int(x["family_hits"])
        assert float(x["null_max_median"]) <= float(x["null_max_95"])
        covered.add((x["start"], x["mode"], x["base"], x["block"]))
    assert len(covered) == len(experiments)


@pytest.mark.parametrize(
    "contamination",
    [
        "daily",
        "close",
        "auction",
        "st",
        "halt",
        "stale",
        "delist",
        "unlock",
        "future_announcement",
    ],
)
def test_morning_projection_rejects_unavailable_data_and_ineligible_orders(
    contamination,
):
    from research.a21337.validation.morning_clock import Instruction, issue

    code = "000001.SZ"
    job = Instruction("20261217", "20261218", code, cfg.LEADER.buy, 0.5)
    listing = ("主板", "19900101", "")
    prices = dict(trade_date=job.day, pre_close=10.01, down_limit=9.01, up_limit=11.01)
    inputs = dict(stk_limit=[prices], stock_st=[], suspend_d=[])
    announcements = []
    buy = issue(job, listing, inputs, announcements)
    assert buy["bid_or_ask"] == 1000 and buy["reference"] == 1001
    if contamination == "daily":
        inputs["daily"] = []
    elif contamination == "close":
        prices["close"] = 11
    elif contamination == "auction":
        inputs["stk_auction"] = []
    elif contamination == "st":
        inputs["stock_st"] = [dict(trade_date=job.day)]
    elif contamination == "halt":
        inputs["suspend_d"] = [
            dict(trade_date=job.day, suspend_timing="", suspend_type="S")
        ]
    elif contamination == "stale":
        prices["trade_date"] = job.asof
    elif contamination == "delist":
        listing = (listing[0], listing[1], "20270106")
    elif contamination == "unlock":
        announcements.append(("20261216", "20270101"))
    else:
        announcements.append(("20261221", "20270101"))
    with pytest.raises(AssertionError):
        issue(job, listing, inputs, announcements)


def test_silent_mornings_cover_both_orders_and_do_not_mutate_market():
    from tests.test_a21337_order_research import panel
    from research.a21337.validation.missed_mornings import Stress, interruption

    a = panel()
    a.sale[2, 2] = False
    a.open[2, 2] = a.low[2, 2] = a.floor[2, 2]
    a.high[2, 2] = 980
    a.mark[2, 2] = 18.4
    p = np.array([[[2], [-1], [1], [-1], [-1], [-1]]], np.int16)
    gate = np.ones((1, a.n), bool)
    rules = np.tile([0, 0, 1, 0, 1, 0, 0, 0, 0, 5000], (1, a.n, 1))
    study = Stress(a, (p, gate, rules), a.days[0], a.days[-1])
    none = np.array([], dtype=int)
    ref, curve, orders = study.run(none, True)
    assert list(orders[:, 2]) == [2, 1] and list(orders[:, 10]) == [2, 4]
    missing_entry = study.run(np.array([1]), True)
    assert not missing_entry[2][0, 7] and missing_entry[0][0] == 1
    assert missing_entry[1][1, 0] == 1
    missing_sale = study.run(np.array([2]), True)
    assert len(missing_sale[2]) == 1 and missing_sale[2][0, 10] == 3
    assert missing_sale[1][2, 2] == 1 and missing_sale[1][2, 5] == -1
    assert missing_sale[1][2, 0] == pytest.approx(0.5 + 0.5 * 9.2 / 9.99)
    assert missing_sale[1][2, 0] != curve[2, 0]
    always = study.run(np.arange(a.n))
    assert always[0] == always[4] == always[6] == 0 and always[5] == 1
    np.testing.assert_array_equal(study.run(none), ref)
    for key in ("allowed", "sale", "valid"):
        np.testing.assert_array_equal(
            getattr(study.q, key), getattr(study.original, key)
        )
    assert [x.tolist() for x in interruption(5, 3)] == [[0, 1, 2], [1, 2, 3], [2, 3, 4]]


def test_morning_absence_draws_are_calendar_based_and_reproducible():
    from research.a21337.validation.missed_mornings import interruption

    def series(length, width):
        result = np.zeros((4096, length), dtype=int)
        for i, days in enumerate(interruption(length, width, len(result), "20200101")):
            result[i, days] = 1
        return result

    daily, grouped = series(27, 1), series(27, 5)
    np.testing.assert_array_equal(series(27, 1), daily)
    for m in (daily, grouped):
        assert 0.09 < m.mean() < 0.11
        assert (np.abs(m.mean(axis=0) - 0.1) < 0.03).all()
    assert (
        np.abs(np.diff(grouped, axis=1)).sum()
        < 0.3 * np.abs(np.diff(daily, axis=1)).sum()
    )


def test_exit_counter_excludes_unfilled_rows_and_treats_true_as_confirmed():
    import pandas as pd
    from research.a21337.validation import trade_audit

    row = dict(
        buy=1000,
        limit=1000,
        opening=1000,
        eligible_morning=True,
        opening_supported=True,
        exit="20261217",
        exit_open=1000,
        ask=900,
        exit_price=1000,
        exit_print=True,
        entry_at_open=True,
        exit_at_open=True,
        exit_special=False,
    )
    delayed_price = dict(row, exit_price=965, exit_at_open=False, exit_print=False)
    missed = dict(
        buy=0,
        limit=1000,
        opening=1010,
        eligible_morning=True,
        opening_supported=False,
        exit="",
    )
    for data in ([row, missed], [row, delayed_price, missed]):
        table = pd.DataFrame(data)
        assert table.exit_print.dtype == object
        counts = trade_audit.counters(table)
        assert counts["closed"] == len(table) - 1
        assert counts["missing_opening_exit"] == len(table) - 2
        assert counts["sell_estimate_differs_from_open"] == len(table) - 2
        assert counts["buy_crossed_at_open"] == 0
        assert counts["buy_equal_at_open"] == counts["filled"]
        assert counts["entry_estimate_differs_from_open"] == 0
        table.loc[0, "exit_print"] = None
        with pytest.raises(ValueError, match="missing"):
            trade_audit.counters(table)


def test_reported_auction_evidence_reconciles_to_filled_orders():
    from research.a21337.validation.tables import take, rows

    flags = audit.read("cross_checks.json")["opening_counts"]
    annual = rows("annual.csv")
    assert len(flags) == 12
    for r in flags:
        closed = take(annual, window=r["start"], variant=r["mode"], period="total")
        assert int(closed["n"]) == r["buy_n"] == r["sell_n"]
        for side in ("buy", "sell"):
            through = r[side + "_through"]
            assert through == sum(
                r[side + "_" + k] for k in ("direct", "proxy", "absent")
            )
            assert through + r[side + "_equal"] <= r[side + "_n"]
            if r["mode"] == "direct_only":
                assert r[side + "_proxy"] == 0
    direct = take(flags, start="20250116", mode="matched")
    assert direct["buy_equal"] == 3 and direct["buy_through"] == 22
    assert direct["buy_direct"] + direct["sell_direct"] == 53
    assert direct["buy_absent"] == direct["sell_absent"] == 0
    assert take(flags, start="20200101", mode="matched")["sell_absent"] == 2


def test_interruption_experiment_reconciles_baselines_and_full_enumeration():
    from research.a21337.validation.tables import take, rows

    studies = rows("missed_mornings.csv")
    ref = rows("annual.csv")
    check = audit.read("cross_checks.json")["clocks"]["interruptions"]
    assert len(studies) == 48 and len(check["windows"]) == 12
    assert sum(int(x["trials"]) for x in studies) == check["total"] == 129860
    assert sum(x["cases"] for x in check["windows"]) == 112
    assert sum(x["rows"] for x in check["windows"]) == 146356
    for window in check["windows"]:
        assert window["buy"] > 0 and window["sell"] > 0 and window["worst"] < 1e-10
    for trial in studies:
        annual = take(
            ref,
            window=trial["start"],
            through=trial["end"],
            variant=trial["mode"],
            period="total",
        )
        assert trial["days"] == annual["trading_days"]
        n = int(trial["trials"])
        assert float(trial["no_sales"]) == 0
        if trial["kind"] == "single":
            assert n == int(trial["days"]) - int(trial["block"]) + 1
            for when in ("worst_date", "peak_date"):
                assert (
                    annual["begin"] <= trial[when] <= annual["end"]
                    and len(trial[when]) == 8
                )
        else:
            assert n == 4096 and not trial["worst_date"] and not trial["peak_date"]
        for item in ("rate", "dd", "gain"):
            assert float(trial[item + "_base"]) == pytest.approx(
                float(annual[item]), abs=1e-10
            )
            assert (
                float(trial[item + "_p05"])
                <= float(trial[item + "_p50"])
                <= float(trial[item + "_p95"])
            )
        assert float(trial["gain_worst_return"]) <= float(trial["gain_p05"])
        assert float(trial["max_dd"]) >= float(trial["dd_p95"])


def test_forward_summary_matches_every_research_window_and_year():
    """Supply shipped values explicitly. Production never opens the study directory."""
    import json
    import re

    from online.a21337 import scorecard
    from research.a21337.validation.tables import rows, take

    match = re.search(
        r'<script type="application/json" id="payload">(.*?)</script>',
        audit.HTML.read_text(encoding="utf8"),
        re.S,
    )
    data = json.loads(match.group(1))
    reference = rows("annual.csv")
    sessions, checks = 0, 0
    for window, block in data["periods"].items():
        for mode in ("matched", "direct_only"):
            nav = block[mode]["nav"]
            dates = [int(d) for d in block["days"]]
            index = {d: i for i, d in enumerate(dates)}
            marks = [
                dict(
                    date=str(d),
                    before=nav[i - 1] if i else 1.0,
                    nav=nav[i],
                    held=False,
                    closed=0,
                    won=0,
                    kind="",
                )
                for i, d in enumerate(dates)
            ]
            for trade in block[mode]["trades"]:
                r = dict(zip(data["fields"], trade, strict=True))
                lo = index[r["entry"]]
                if not r["buy"]:
                    marks[lo]["kind"] = "未成交"
                    continue
                hi = index[r["sell"]]
                for m in marks[lo:hi]:
                    m["held"] = True
                marks[lo]["kind"] = "模型买入"
                marks[hi].update(
                    kind="模型卖出", closed=1, won=int(r["portfolio_gain"] > 0)
                )
            sessions += len(marks)
            for year in ["total", *sorted({m["date"][:4] for m in marks})]:
                sample = (
                    marks
                    if year == "total"
                    else [m for m in marks if m["date"].startswith(year)]
                )
                actual = scorecard.summarize(sample)
                expected = take(reference, window=window, variant=mode, period=year)
                for x, y in [
                    ("n", "closed"),
                    ("w", "won"),
                    ("holding_days", "holding_days"),
                    ("rate", "win_rate"),
                    ("gain", "cumulative_return"),
                    ("dd", "max_drawdown"),
                ]:
                    if expected[x]:
                        assert float(expected[x]) == pytest.approx(
                            actual[y], rel=1e-8, abs=5e-9
                        )
                    else:
                        assert actual[y] is None
                checks += 1
    assert sessions == 15802 and checks == 78

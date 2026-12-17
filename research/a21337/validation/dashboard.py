"""Build an offline human-readable account review from reconciled daily and order ledgers.

No Tushare access, official plan generation or remote publication. Never replace
the longer-window results by chaining the returns of independently restarted runs.
"""

from __future__ import annotations

import argparse
import json
from math import isclose
from pathlib import Path

import numpy as np
import pandas as pd

from config import a21337 as cfg

from .data import ARTIFACTS, END, OUT, ROOT, digest, read

HERE = Path(__file__).resolve().parent
RECORDS = HERE / "records"
SOURCE = OUT / "release_results"
HTML = ROOT / "docs" / "A21337_REVIEW.html"
PERIODS = ("20200101", "20220101", "20240101", "20250116", "20170101", "20110101")
MODES = ("matched", "direct_only")
TERMS = (
    "begin end trading_days n w rate gain dd peak trough recovery holding_days".split()
)
# Units are fen for prices and one for returns, including the account-level return.
LEDGER = """signal entry code branch morning_ref limit opening low buy eligible_morning
trigger reason sell ask sold exit_open extra_days holding_days entry_evidence exit_evidence
first_day_stock first_day_portfolio adjusted_return portfolio_gain used_fraction corporate_action""".split()
INTEGER = set(LEDGER[:20] + ["corporate_action"]) - {"code"}


def brief(record):
    return {k: record[k] for k in TERMS if k in record}


def table_data(frame):
    """Strict types and missing data encoded as null, never as a fabricated zero price."""
    for row in frame[LEDGER].itertuples(index=False, name=None):
        yield [
            None
            if pd.isna(value)
            else int(value)
            if field in INTEGER
            else str(value)
            if field == "code"
            else round(float(value), 9)
            for field, value in zip(LEDGER, row, strict=True)
        ]


def packet(folder):
    report = read(folder / "report.json")
    proof = read(folder / "cash_proof.json")
    live = read(folder / "production.json")
    minute = read(folder / "minute_review.json")
    q = report["total"]
    assert live["fingerprint"] == cfg.FINGERPRINT
    assert live["max_error"] < 1e-8 and proof["abs_error"] < 1e-8
    assert live["closed"] == proof["closed"] == q["n"]
    assert q["w"] == proof["won"] and q["end_held"] == 0 and not proof["held"]
    assert isclose(proof["nav"], 1 + q["gain"], abs_tol=1e-8)
    daily = pd.read_csv(folder / "daily.csv", dtype={"day": str})
    assert (
        len(daily) == q["trading_days"]
        and daily.day.is_unique
        and daily.day.is_monotonic_increasing
    )
    assert daily.day.iloc[0] == q["begin"] and daily.day.iloc[-1] == q["end"]
    assert isclose(daily.nav.iloc[-1], proof["nav"], abs_tol=1e-9)
    levels = np.r_[1.0, daily.nav.to_numpy()]
    assert np.allclose(
        1 - levels[1:] / np.maximum.accumulate(levels)[1:], daily.dd, atol=1e-9
    )
    assert abs(q["dd"] - daily.dd.max()) < 1e-9

    receipts = pd.read_csv(folder / "orders.csv")
    trades = pd.read_csv(folder / "cash_proof.csv")
    assert len(receipts) == proof["orders"] and len(trades) == proof["closed"]
    joint = ["signal", "entry", "code", "branch", "buy"]
    link = receipts[
        [
            *joint,
            "morning_ref",
            "limit",
            "opening",
            "low",
            "eligible_morning",
            "trigger",
            "reason",
            "exit_open",
        ]
    ].merge(trades, how="left", on=joint, validate="one_to_one")
    assert link.sell.notna().sum() == q["n"]
    assert link.entry.is_unique and link.entry.is_monotonic_increasing
    bought = link.loc[link.buy > 0]
    assert (bought.entry < bought.sell).all() and (bought.sell > bought.trigger).all()
    assert (bought.low < bought.limit).all() and (
        bought.used_fraction <= 0.50000001
    ).all()
    assert isclose(np.prod(1 + trades.portfolio_gain), proof["nav"], abs_tol=1e-9)
    assert (trades.adjusted_return > 1e-11).sum() == q["w"]
    for y, metrics in report["annual"].items():
        block = daily.loc[daily.day.str.startswith(y)]
        assert int(block.closed.sum()) == metrics["n"]
        assert int(block.won.sum()) == metrics["w"]
        assert isclose(np.exp(block.logret.sum()) - 1, metrics["gain"], abs_tol=1e-9)
    return daily.day.tolist(), dict(
        total=brief(q),
        annual={y: brief(x) for y, x in report["annual"].items()},
        minutes={
            k: minute[k]
            for k in ("verified", "symbol_days", "orders", "crossed", "direct_at_open")
        },
        observed=minute["observed"]["dd"],
        conservative=minute["conservative"]["dd"],
        events=live["events"],
        nav=daily.nav.round(9).tolist(),
        trades=list(table_data(link)),
        log=proof["total_log"],
        entrylog=proof["entry_log"],
        branch=report["by_branch"],
        removed=report["removed"],
    )


def dataset(periods=PERIODS):
    result = dict(
        profile=cfg.RULE_PROFILE, fingerprint=cfg.FINGERPRINT, fields=LEDGER, periods={}
    )
    for start in periods:
        root = SOURCE / "earlier" if start == "20110101" else SOURCE
        stop = "20161230" if start == "20110101" else END
        block = {}
        meta = read(root / "study.json")
        assert meta["fingerprint"] == cfg.FINGERPRINT
        assert meta["comparison_sha"] == digest(root / "comparisons.csv")
        for mode in MODES:
            days, entry = packet(root / mode / (start + "_" + stop))
            assert days == block.setdefault("days", days)
            block[mode] = entry
        block["alternatives"] = {
            x["study"]: brief(x)
            for x in meta["studies"]
            if x["through_date"] == stop and x["from_date"] == start
        }
        for mode in MODES:
            assert block[mode]["total"] == block["alternatives"][mode]
        if start == "20250116":
            assert block["matched"]["nav"] == block["direct_only"]["nav"]
        if start == "20220101":
            prior = OUT / "evaluation/comparison/20220101"
            summary = read(prior / "report.json")["original"]
            initial = pd.read_csv(prior / "original.csv", dtype={"day": str})
            assert initial.day.tolist() == days
            assert np.isclose(initial.nav.iloc[-1], 1 + summary["total"]["gain"])
            block["archive"] = dict(
                total=brief(summary["total"]),
                annual={y: brief(x) for y, x in summary["annual"].items()},
            )
        result["periods"][start] = block
    return result


def page(data):
    src = (HERE / "review_template.html").read_text(encoding="utf8")
    assert src.count("__PAYLOAD__") == 1
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    html = src.replace("__PAYLOAD__", raw.replace("<", r"\u003c"))
    assert len(html.encode("utf8")) < 1_000_000
    return html


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true")
    p.add_argument(
        "--sample",
        action="store_true",
        help="Render only the earlier stress window to the artifact directory",
    )
    args = p.parse_args()
    data = dataset(("20110101",) if args.sample else PERIODS)
    contents = page(data)
    destination = ARTIFACTS / "review_sample.html" if args.sample else HTML
    if args.check:
        if destination.read_text(encoding="utf8") != contents:
            raise SystemExit("Rebuild the review after validating source evidence.")
    else:
        destination.write_text(contents, encoding="utf8", newline="\n")
    print(
        destination.name,
        len(data["periods"]),
        destination.stat().st_size,
        digest(destination),
    )


if __name__ == "__main__":
    main()

"""Reconcile the chosen model using identical production opening tests on every stock-day.

All evaluation windows, pricing alternatives and the earlier proxy trail are
retained. No signal is re-ranked by this module.
"""

from __future__ import annotations

import argparse
from copy import copy
from unittest.mock import patch

import numpy as np
import pandas as pd

from config import a21337 as cfg
from . import (
    auction_risk,
    baseline as b,
    decision_path,
    evidence as ev,
    execution as ex,
    fill_audit,
    intraday,
    minute_bound,
    minutes,
    order_sources,
    print_source,
    resilience as rs,
    sizing,
    transfer,
    trade_audit,
    verified_orders as vo,
)
from .data import OUT, read, put, digest

ROOT = OUT / "release_results"
SAMPLES = 2000


def context(older, *, initial=False):
    if older and not initial:
        from . import extended_panel, distant_panel, distant_source

        a = extended_panel.load()
        s = extended_panel.signals(a)
        starts = [distant_panel.START]
        end = distant_source.END
        raw = vo.ROOT / "earlier"
    else:
        a, s, starts, end, raw = order_sources.context(older)
    source = print_source.ROOT / "earlier" if older else print_source.ROOT
    root = ROOT / "earlier" if older else ROOT
    file = source / "passed.npy"
    assert read(source / "coverage.json")["sha"] == digest(file)
    checked = copy(a)
    checked.auction = np.load(file)
    assert checked.auction.shape == a.auction.shape
    assert checked.auction.dtype == np.bool_
    assert not (checked.auction & (a.open <= 0)).any()
    assert cfg.BUDGET_BP == rs.SPLIT and cfg.CAPITAL_SHA == digest(sizing.FILE)
    return checked, s, starts, end, root, raw, a


def windows(older, first, end):
    if older:
        return [(first, end)]
    return list(
        dict.fromkeys(
            [
                *vo.HISTORY,
                ("20170101", "20211231"),
                ("20200101", "20231231"),
                ("20220101", "20250115"),
                ("20200101", "20250115"),
            ]
        )
    )


def sensitivity(a, s, starts, end, root):
    official_range = [(v, end) for v in starts if v != "20250116"]
    with (
        patch.object(rs, "ROOT", root),
        patch.object(b, "START", min(starts)),
        patch.object(b, "RANGES", official_range),
        patch.object(b, "history", lambda q: q.market.copy()),
    ):
        rs.sensitivity(a, s, SAMPLES)


def accounting(older):
    a, s, starts, end, root, raw, legacy = context(older)
    root.mkdir(exist_ok=True, parents=True)
    first = min(starts)
    summary = []
    direct = vo.prices(a, True)
    meta = dict(
        rule=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        sha_capital=digest(sizing.FILE),
        screening=cfg.SEEDS["prior"],
        windows=starts,
    )
    paths = windows(older, first, end)
    for start, stop in paths:
        for label, quotes, signals, mode in [
            ("matched", a, s, ex.RANGE),
            ("direct_only", direct, s, ex.RANGE),
            ("old_proxy", legacy, s, ex.RANGE),
            ("full", a, rs.prefund(s, 10000), ex.RANGE),
            ("quarter", a, rs.prefund(s, 2500), ex.RANGE),
            ("open_cancel", a, rs.prefund(s, 10000), ex.OLD_OPEN),
            ("later", a, s, ex.RANGE_DELAY),
            ("floor", a, s, ex.RANGE_DEFER),
            ("one_tick", a, s, ex.RANGE_TICK),
            ("no_improvement", a, s, ex.ADVERSE),
            ("touch", a, s, ex.RANGE_TOUCH),
        ]:
            df, rows = b.run(quotes, signals, start, stop, mode)
            result = ev.summary(df)
            summary.append(
                dict(study=label, from_date=start, through_date=stop, **result)
            )
            if label not in ("matched", "direct_only", "full", "open_cancel"):
                continue
            if start not in starts or stop != end:
                continue
            folder = root / label / (start + "_" + end)
            folder.mkdir(exist_ok=True, parents=True)
            if label in ("full", "open_cancel"):
                df.to_csv(folder / "daily.csv", index=False)
                put(folder / "report.json", ev.summarize_path(df))
                continue
            with patch.object(rs, "ROOT", root / label):
                record = rs.operate(quotes, s, start, end, False)
            assert record["total"] == result
            # The frozen research summary inverted a nullable object column.
            # Recount only the descriptive execution flags on the released ledger.
            released = trade_audit.corrected(folder)
            assert released["total"] == record["total"]
            put(folder / "report.json", released)
            proof = decision_path.review(quotes, s, a.market, start, end)
            put(folder / "production.json", proof)
            if label == "matched" and start != "20250116":
                risk = auction_risk.measure(quotes, s, start, end, SAMPLES)
                put(folder / "opening_risk.json", risk)
            print(
                "verified",
                start,
                label,
                result["w"],
                result["n"],
                round(result["gain"], 5),
                round(result["dd"], 5),
                flush=True,
            )
    file = root / "comparisons.csv"
    pd.DataFrame(summary).to_csv(file, index=False)
    put(root / "study.json", dict(**meta, comparison_sha=digest(file), studies=summary))
    if not older:
        # On actual order dates the separately downloaded issuer data must agree.
        audit = read(raw / "verification/summary.json")["summary"]
        for sample in summary:
            v = sample["from_date"]
            if (
                sample["study"] == "matched"
                and v in starts
                and sample["through_date"] == end
            ):
                for k in ("n", "w", "dd", "gain"):
                    assert np.isclose(sample[k], audit[v][k], rtol=1e-10, atol=1e-10), (
                        v,
                        k,
                        sample[k],
                        audit[v][k],
                    )


def minute(older, fetch):
    a, s, starts, end, root, raw, _ = context(older)
    original = read(raw / "minutes.json")
    selected = {}
    for q in (a, vo.prices(a, True)):
        for start in starts:
            _, orders = b.run(q, s, start, end)
            for code, days in minutes.needed(q, orders).items():
                selected.setdefault(code, set()).update(days)
    available = original["hashes"].copy()
    if fetch:
        minutes.gather(a, selected, root, 1.06)
        assert not read(root / "minutes.json")["failed"]
    elif not (root / "minutes.json").exists():
        for code, dates in selected.items():
            for t in sorted(dates):
                assert code + "_" + a.days[t] in available
        put(root / "minutes.json", original)
    manifest = read(root / "minutes.json")["hashes"]
    assert all(v == manifest[k] for k, v in available.items() if k in manifest)
    for label, q in (("matched", a), ("direct_only", vo.prices(a, True))):
        for start in starts:
            df, rows = b.run(q, s, start, end)
            folder = root / label / (start + "_" + end)
            stored = pd.read_csv(folder / "daily.csv")
            np.testing.assert_allclose(df.nav, stored.nav, rtol=1e-12)
            intraday.valuation(q, df, rows, dict(ask=b.SALE), folder, manifest)
            with patch.object(fill_audit, "HOME", root / label / "raw_minutes"):
                fill_audit.check(folder, manifest, start)
    with patch.object(order_sources, "context", return_value=(a, s, starts, end, root)):
        minute_bound.run(older)


def robustness(older):
    a, s, starts, end, root, _, _ = context(older)
    if not older:
        sensitivity(a, s, starts, end, root / "matched")
    with patch.object(order_sources, "context", return_value=(a, s, starts, end, root)):
        transfer.run(older, n=SAMPLES)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--older", action="store_true")
    p.add_argument("--minute", action="store_true")
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--robustness", action="store_true")
    args = p.parse_args()
    if args.minute:
        minute(args.older, args.fetch)
    elif args.robustness:
        robustness(args.older)
    else:
        accounting(args.older)

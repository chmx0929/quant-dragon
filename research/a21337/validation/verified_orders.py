"""Recalculate the fixed strategy after the disclosure and relisting checks.

Keeps all pre-review outputs. Only dating, incident coverage, uncapped
relists and exact numerical market observations may differ from the raw control.
"""

from __future__ import annotations

from copy import copy
from unittest.mock import patch
import argparse
import numpy as np
import pandas as pd

from . import (
    aligned_signal,
    baseline as b,
    bridge_2017 as extension,
    decision_path,
    distant_test as first,
)
from . import (
    evidence as ev,
    fill_audit,
    intraday,
    lock,
    minutes,
    offers,
    resilience,
    sizing,
    vintage_review,
    exact_inputs,
)
from .data import OUT, END, put, digest, read, tape

ROOT = OUT / "verified"
FIRST = "20170101"
HISTORY = [
    (FIRST, END),
    (FIRST, "20191231"),
    *b.RANGES,
    ("20220101", "20231231"),
    ("20250116", END),
]
MAIN = [b.OFFICIAL, b.COMMON, b.RECENT, FIRST, "20250116"]


def original():
    """Read the original universe, replacing only objectively invalid price bands and exact market values."""
    lock.verified()
    a = offers.proxy(tape(END), earlier=True)
    extension.add_openings(a)
    m = b.history(a)
    blocks = []
    a.features = a.features.copy()
    for tag, summary in (("past", "reconstruction_past"), ("recent", "market_recent")):
        exact_inputs.corrected(a, tag, summary)
        path = OUT / ("market_" + tag + ".csv")
        assert digest(path) == read(OUT / (summary + ".json"))["market_sha"]
        blocks.append(
            pd.read_csv(path, dtype={"day": str}, float_precision="round_trip")
        )
    correct = pd.concat(blocks, ignore_index=True)
    assert np.array_equal(correct.day, a.days)
    for k in ["advance", "above20", "market_vol"]:
        m[k] = correct[k]
    assert np.array_equal(m.score, correct.sentiment) and np.array_equal(
        m["count"], correct.limit_up
    )
    a.market = m
    bounded = (a.ceil < 9999900) & (a.floor > 0) & (a.ceil > a.floor)
    idx = np.argwhere(a.valid & ~bounded)
    exclusion = {(str(a.days[t]), str(a.codes[j])) for t, j in idx}
    assert exclusion == {
        (x["day"], x["code"])
        for x in read(OUT / "reconstruction_past.json")["uncapped"]
    }
    for key in ("valid", "eligible", "allowed", "buy", "sale", "executable"):
        setattr(a, key, getattr(a, key) & bounded)
    return a


def fixed(a):
    return sizing.adjust(a, first.inputs(a, FIRST), sizing.method())


def formal():
    a = vintage_review.apply(aligned_signal.apply(original()))
    return a, fixed(a)


def prices(a, direct_only):
    if not direct_only:
        return a
    out = copy(a)
    out.auction = a.auction.copy()
    out.auction[a.days < "20250116"] = False
    return out


def evaluate():
    from config import a21337 as cfg

    assert cfg.BUDGET_BP == resilience.SPLIT
    assert cfg.SEEDS["prior"] == digest(vintage_review.ROOT / "prior.json")
    standard = aligned_signal.apply(original())
    current = vintage_review.apply(standard)
    s = fixed(current)
    base = fixed(standard)
    changed = base[0][0, :, 0] != s[0][0, :, 0]

    def affected(p):
        return np.where(p[0][0, :, 0] < 0, "", current.codes[p[0][0, :, 0]])

    assert np.array_equal(base[1], s[1]) and np.array_equal(base[2], s[2])
    assert np.all((~changed) | (base[0][0, :, 0] >= 0))
    idx = np.flatnonzero(changed)
    assert not current.eligible[idx, base[0][0, idx, 0]].any()
    ROOT.mkdir(exist_ok=True, parents=True)
    pd.DataFrame(
        dict(
            day=current.days[changed],
            before=affected(base)[changed],
            after=affected(s)[changed],
        )
    ).to_csv(ROOT / "risk_delta.csv", index=False)
    print(len(idx), "changes before portfolio constraints", flush=True)
    meta = dict(
        profile=cfg.RULE_PROFILE,
        fingerprint=cfg.FINGERPRINT,
        capital=digest(sizing.FILE),
        risk=digest(vintage_review.ROOT / "prior.json"),
        prior=digest(OUT / "rule_addendum.json"),
        identities=digest(OUT / "identity/adjustments.json"),
        changed_days=len(idx),
        cases=int((standard.eligible & ~current.eligible).sum()),
        studies=[],
    )
    veto = vintage_review.apply(standard, no_replace=True)
    cautious = vintage_review.apply(standard, ignore_resolutions=True)
    strict = fixed(cautious)
    for name, quotes, signals in [
        ("previous_filter", standard, base),
        ("skip_without_replacement", veto, base),
        ("no_early_release", cautious, strict),
        ("with_proxy", current, s),
        ("direct_only", prices(current, True), s),
    ]:
        for start, end in HISTORY:
            df, rows = b.run(quotes, signals, start, end)
            record = ev.summary(df)
            meta["studies"].append(
                dict(study=name, from_date=start, through_date=end, **record)
            )
            if (
                name == "previous_filter"
                and start in (b.OFFICIAL, b.COMMON, b.RECENT, b.START)
                and end == END
            ):
                assert record == read(resilience.folder(start) / "report.json")["total"]
            if name not in ("with_proxy", "direct_only"):
                continue
            dest = ROOT / name
            with patch.object(resilience, "ROOT", dest):
                record_full = resilience.operate(
                    quotes, signals, start, end, review=False
                )
                assert record_full["total"] == record
                if start in MAIN and end == END:
                    proof = decision_path.review(
                        quotes, signals, quotes.market, start, end
                    )
                    put(resilience.folder(start, end) / "production.json", proof)
            if start == b.OFFICIAL and end == END:
                print(name, record, flush=True)
    put(ROOT / "study.json", meta)
    pd.DataFrame(meta["studies"]).to_csv(ROOT / "comparisons.csv", index=False)


def paths(a, s):
    return {start: b.run(a, s, start, END) for start in MAIN}


def minute_audit(fetch, delay):
    a, s = formal()
    desired = {}
    for test in (a, prices(a, True)):
        for _, records in paths(test, s).values():
            for code, dates in minutes.needed(test, records).items():
                desired.setdefault(code, set()).update(dates)
    if fetch:
        minutes.gather(a, desired, ROOT, delay)
    manifest = read(ROOT / "minutes.json")
    assert not manifest["failed"] and manifest["cached"] == sum(
        len(v) for v in desired.values()
    )
    for name, direct in (("with_proxy", False), ("direct_only", True)):
        quotes = prices(a, direct)
        for start, (df, records) in paths(quotes, s).items():
            folder = ROOT / name / (start + "_" + END)
            assert np.allclose(
                pd.read_csv(folder / "daily.csv").nav, df.nav, rtol=1.0e-10
            )
            intraday.valuation(
                quotes, df, records, dict(ask=b.SALE), folder, manifest["hashes"]
            )
            with patch.object(fill_audit, "HOME", ROOT / name / "raw_minutes"):
                fill_audit.check(folder, manifest["hashes"], start)


def robustness(samples):
    a, s = formal()
    with (
        patch.object(resilience, "ROOT", ROOT / "with_proxy"),
        patch.object(b, "START", FIRST),
        patch.object(
            b, "RANGES", [(start, END) for start in MAIN if start != "20250116"]
        ),
    ):
        with patch.object(b, "history", lambda panel: panel.market.copy()):
            resilience.sensitivity(a, s, samples)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--gap", type=float, default=1.0)
    parser.add_argument("--neighbors", type=int)
    args = parser.parse_args()
    if args.minutes:
        minute_audit(args.fetch, args.gap)
    elif args.neighbors:
        robustness(args.neighbors)
    else:
        evaluate()

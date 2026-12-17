"""Append historical risk evidence without changing the original handoff, stocks or model weights."""

from __future__ import annotations

from pathlib import Path
from collections import defaultdict
from copy import copy
import json

import numpy as np
import pandas as pd

from online.a21337 import provider as src, risk
from . import old_notices, sizing, source_union, matched_notices
from .data import digest, read, put, OUT
from . import historical_unlock, other_issuers

HERE = Path(__file__).parent
ROOT = OUT / "old_cases"
POLICY = HERE / "HISTORICAL_RISK.md"
CLEAR = HERE / "prior_clearance.json"


def review():
    """Do not use a later headline, company rename or the passage of time to clear an event."""
    contract = read(OUT / "rule_addendum.json")
    assert contract["sha"] == digest(POLICY) and contract["capital"] == digest(
        sizing.FILE
    )
    source = source_union.ROOT / "additional.csv"
    audit = read(source_union.ROOT / "summary.json")
    assert audit["records"] == digest(source)
    assert audit["policy"] == digest(HERE / "DISCLOSURE_AUDIT.md")
    data = pd.concat(
        [pd.read_csv(source, dtype=str, keep_default_na=False), other_issuers.other()],
        ignore_index=True,
    )
    assert not data.duplicated(["code", "day", "title"]).any()
    exceptions = {}
    for x in [*read(CLEAR), *matched_notices.approved()]:
        key = x["code"], x["opened"], x["title"].strip()
        assert key not in exceptions and x["opened"] <= x["published"] <= "20261216"
        assert (
            x["page"] >= 1 and x["basis"].strip() and x["source"].startswith("https://")
        )
        exceptions[key] = src.add(x["published"], 1)
    cases = defaultdict(list)
    for row in data.itertuples():
        assert (
            risk.MAIN.fullmatch(row.code)
            and old_notices.FIRST <= row.day <= source_union.CURRENT
        )
        assert row.close >= row.day and row.morning >= row.day
        k = row.code, row.day, row.title.strip()
        cases[k].append([row.close, row.morning])
    assert set(exceptions) <= set(cases), set(exceptions) - set(cases)
    return [
        dict(
            code=k[0],
            day=k[1],
            title=k[2],
            close=min(p[0] for p in views),
            morning=min(p[1] for p in views),
            resolved=exceptions.get(k, ""),
        )
        for k, views in sorted(cases.items())
    ]


def export():
    records = review()
    ROOT.mkdir(exist_ok=True, parents=True)
    pd.DataFrame(records).to_csv(ROOT / "timeline.csv", index=False)
    active = [
        [x["code"], x["day"], x["title"]]
        for x in records
        if (not x["resolved"] or x["resolved"] > "20261217")
        and x["close"] <= "20261217"
    ]
    assert len(set(map(tuple, active))) == len(active) > 0
    header = dict(
        asof="20261216",
        through="20261216",
        type="historical_pending",
        combined=digest(source_union.ROOT / "additional.csv"),
        other=digest(other_issuers.PATH),
        matched=digest(matched_notices.FILE),
        timeline=digest(ROOT / "timeline.csv"),
        review=digest(CLEAR),
    )
    packed = (
        json.dumps(header, ensure_ascii=False, indent=2)[:-2]
        + ',\n  "pending": [\n    '
    )
    packed += (
        ",\n    ".join(json.dumps(i, ensure_ascii=False) for i in active) + "\n  ]\n}\n"
    )
    target = ROOT / "prior.json"
    target.write_text(packed, encoding="utf8", newline="\n")
    assert read(target) == dict(**header, pending=active)
    counts = read(source_union.ROOT / "summary.json")
    report = dict(
        **header,
        source=counts,
        rows=len(records),
        pending=len(active),
        securities=len({row[0] for row in active}),
        fingerprint=digest(target),
    )
    put(ROOT / "report.json", report)
    print(report, flush=True)


def masks(a, ignore_resolutions=False):
    r = read(ROOT / "report.json")
    assert r["timeline"] == digest(ROOT / "timeline.csv") and r["review"] == digest(
        CLEAR
    )
    assert r["matched"] == digest(matched_notices.FILE)
    assert r["other"] == digest(other_issuers.PATH)
    rows = pd.read_csv(ROOT / "timeline.csv", dtype=str, keep_default_na=False)
    idx = {str(c): k for k, c in enumerate(a.codes)}
    close = np.zeros_like(a.valid)
    morning = np.zeros_like(a.valid)
    for row in rows.itertuples():
        if row.code not in idx:
            continue
        j = idx[row.code]
        stop = (
            a.n
            if not row.resolved or ignore_resolutions
            else int(a.days.searchsorted(row.resolved))
        )
        for target, d in ((close, row.close), (morning, row.morning)):
            assert d >= row.day
            target[int(a.days.searchsorted(d)) : stop, j] = True
    extra = historical_unlock.masks(a)
    return close | extra, morning | extra


def apply(a, *, no_replace=False, ignore_resolutions=False):
    """Use each case from its own known day. Resolved cases stop blocking only after publication."""
    shadow = copy(a)
    close, pre = masks(a, ignore_resolutions=ignore_resolutions)
    if no_replace:
        pre[1:] |= close[:-1]
    else:
        shadow.eligible = a.eligible & ~close
    shadow.allowed = a.allowed & ~pre
    if hasattr(a, "buy"):
        shadow.buy = a.buy & shadow.allowed
    assert not np.any(shadow.allowed & ~a.allowed) and not np.any(
        shadow.eligible & ~a.eligible
    )
    return shadow


if __name__ == "__main__":
    export()

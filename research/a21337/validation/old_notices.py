"""Pre-2015 issuer history. Flag unverified older cases for an additive safety check.

The dated files used for model selection and the handoff seed must never be
edited by this importer. Titles alone do not authorise clearance of another event.
"""

from __future__ import annotations

import argparse
from time import monotonic, sleep
import pandas as pd

from online.a21337 import risk
from . import distant_risk, distant_source, issuer_check
from .data import ARTIFACTS, put, read, digest

HOME = ARTIFACTS / "issuer_prior"
FIRST = "19900101"
LAST = "20141231"


def universe():
    master = distant_risk.verified(distant_source.FOLDER / "master.parquet")
    selected = master[
        master.list_date.le(LAST)
        & (master.delist_date.eq("") | master.delist_date.ge("20100101"))
    ]
    return sorted(set(selected.ts_code) | {"000022.SZ", "000043.SZ"})


def fetch(gap):
    codes = universe()
    failed = []
    rows = {}
    print("prior issuers", len(codes), flush=True)
    service = issuer_check.Loader(gap)
    tick = monotonic()
    for i, code in enumerate(codes):
        path = HOME / "past" / (code + ".json")
        try:
            if path.exists():
                data = read(path)
                assert (
                    data["code"] == code
                    and data["first"] == FIRST
                    and data["last"] == LAST
                )
            else:
                frame = service.news(code, FIRST, LAST)
                relevant = frame[
                    frame.title.str.contains(
                        "立案|稽查|处罚|调查|结案|监管措施|结论|警示函|证监会|决定书",
                        na=False,
                    )
                ]
                data = dict(
                    code=code,
                    first=FIRST,
                    last=LAST,
                    rows=len(frame),
                    earliest=frame.ann_date.min() if not frame.empty else "",
                    latest=frame.ann_date.max() if not frame.empty else "",
                    titles=sorted(
                        relevant[["ann_date", "rec_time", "title"]]
                        .drop_duplicates()
                        .fillna("")
                        .values.tolist()
                    ),
                )
                put(path, data)
            rows[code] = digest(path)
        except (ValueError, KeyError, AssertionError, TypeError) as exc:
            failed.append([code, type(exc).__name__])
            print("gap", code, type(exc).__name__, flush=True)
            if len(failed) > 8:
                raise
            sleep(1.0)
        if i % 150 == 0:
            print(
                i,
                len(rows),
                len(failed),
                service.calls,
                round(monotonic() - tick, 1),
                flush=True,
            )
    put(HOME / "manifest.json", dict(files=rows, failed=failed, required=len(codes)))
    assert not failed and len(rows) == len(codes)


def inventory():
    from research.p01.business_grid.discovery import pool

    files = read(HOME / "manifest.json")
    assert not files["failed"] and list(files["files"]) == universe()
    n = 0
    by_code = []
    records = []
    for code, sig in files["files"].items():
        path = HOME / "past" / (code + ".json")
        assert digest(path) == sig
        info = read(path)
        n += info["rows"]
        by_code.append(
            dict(code=code, n=info["rows"], first=info["earliest"], last=info["latest"])
        )
        for d, stamp, title in info["titles"]:
            cls = risk.categorise(title)
            expanded = pool.case_kind(title, True)
            if cls == "case" or expanded == 1:
                kind = "case"
            elif cls == "review" or expanded == -1:
                kind = "review"
            else:
                kind = "other"
            records.append([code, d, stamp, title, kind])
    table = pd.DataFrame(records, columns=["code", "day", "time", "title", "kind"])
    table.to_csv(HOME / "titles.csv", index=False)
    pd.DataFrame(by_code).to_csv(HOME / "issuers.csv", index=False)
    summary = dict(
        scanned=n,
        filtered=len(table),
        companies=len(by_code),
        empty=sum(r["n"] == 0 for r in by_code),
        case_rows=int(table.kind.eq("case").sum()),
        cases=int(table[table.kind.eq("case")].code.nunique()),
        titles=digest(HOME / "titles.csv"),
    )
    put(HOME / "totals.json", summary)
    print(summary, flush=True)
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--gap", type=float, default=1.0)
    args = parser.parse_args()
    if args.fetch:
        fetch(args.gap)
    inventory()

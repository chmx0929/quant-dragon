"""Check supplementary risk titles which the original ledger tagged as 'other'."""

from __future__ import annotations

from pathlib import Path
import pandas as pd

from online.a21337 import risk
from research.p01.business_grid.discovery import event_checks as ec, pool
from . import (
    source_union as union,
    notice_index as cn,
    paper_catalog as catalog,
    document_check as docs,
)
from .data import read, put, digest

ROOT = union.ROOT
PATH = ROOT / "original_other.csv"
REVIEW = ROOT / "original_other.json"
PAPERS = catalog.FOLDER / "other.json"
POLICY = ROOT / "other_contract.json"
ORIG = ec.DIR / "cases_verified/instruments.csv"


def contract():
    rule = read(POLICY)
    assert rule["source"] == digest(ORIG)
    assert rule["document"] == digest(Path(__file__).with_name("OTHER_ISSUERS.md"))
    assert rule["prior"] == digest(ROOT / "evidence_contract.json")
    return digest(POLICY)


def other():
    meta = read(REVIEW)
    assert contract() == meta["contract"] and meta["events"] == digest(PATH)
    assert meta["catalog"] == digest(PAPERS)
    return pd.read_csv(PATH, dtype=str, keep_default_na=False)


def inventory():
    stamp = contract()
    q = pd.read_csv(ORIG, dtype=str, keep_default_na=False)
    recent = q[q.action.eq("其他") & q.disclosed.le(union.CURRENT)].copy()

    def used(title):
        return not union.excluded(title) and (
            risk.categorise(title) == "case" or pool.case_kind(title, True) == 1
        )

    overlay = recent[recent.title.map(used)].copy()
    data = overlay[
        [
            "code",
            "disclosed",
            "title",
            "close_seen",
            "open_seen",
            "party",
            "url",
            "evidence",
        ]
    ].rename(
        columns={"disclosed": "day", "close_seen": "close", "open_seen": "morning"}
    )
    data = data.sort_values(["code", "day", "title"]).drop_duplicates()
    assert not data.duplicated(["code", "day", "title"]).any()
    assert (
        data.code.str.fullmatch(risk.MAIN).all()
        and (data.day <= data.close).all()
        and (data.day <= data.morning).all()
    )
    assert set(data.url).isdisjoint(
        set(pd.read_csv(ROOT / "additional.csv", dtype=str).url)
    )
    data.to_csv(PATH, index=False)
    papers = {}
    earliest = data.groupby("code").day.min().to_dict()

    def include(code, day, title, url, role, row=None):
        match = catalog.PUBLIC.fullmatch(url)
        if not match or code not in earliest or day < earliest[code]:
            return
        info = dict(
            code=code,
            day=day,
            title=title,
            url=url,
            role=role,
            source="project" if row is not None else "cninfo",
        )
        if row is not None:
            info.update(
                local_key=row.key,
                local_sha=row.sha,
                error={"文字": "", "识别": "image"}.get(row.method, "missing"),
            )
        papers.setdefault(match[1], info)

    for row in overlay.itertuples():
        include(row.code, row.disclosed, row.title, row.url, "start", row)
    for row in q[q.code.isin(earliest)].itertuples():
        if catalog.case_sources.CLEAR.search(row.title) and not catalog.EXCLUDE.search(
            row.title
        ):
            include(row.code, row.disclosed, row.title, row.url, "finish", row)
    for row in cn.load("proof").itertuples():
        if catalog.case_sources.CLEAR.search(row.title) and not catalog.EXCLUDE.search(
            row.title
        ):
            include(row.code, row.date, row.title, cn.URL + row.file, "finish")
    put(PAPERS, papers)
    meta = dict(
        contract=stamp,
        events=digest(PATH),
        catalog=digest(PAPERS),
        rows=len(data),
        symbols=data.code.nunique(),
        documents=len(papers),
        parties=data.party.value_counts().to_dict(),
    )
    put(REVIEW, meta)
    print(meta, flush=True)
    catalog.local(papers, docs.TEMP)
    print(
        "missing",
        sum(not (docs.TEMP / (k + ".json")).exists() for k in papers),
        flush=True,
    )


if __name__ == "__main__":
    inventory()

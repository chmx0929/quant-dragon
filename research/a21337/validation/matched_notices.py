"""Consolidate recurring filings only by exact case identifiers and corroborating dates.

A recognized linkage adds a dated veto interval. It cannot clear an original
case, a separate case on the same security or any preexisting manual veto.
"""

from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import json
import re
import unicodedata

import pandas as pd
from research.p01.business_grid.discovery import event_checks as ec
from . import document_check as dc, paper_catalog as papers, source_union as union
from .data import digest, put, read

HERE = Path(__file__).parent
ROOT = union.ROOT
POLICY = HERE / "EVIDENCE_RULES.md"
FILE = HERE / "matched_case_links.json"
MANUAL = HERE / "prior_clearance.json"
FINAL = re.compile(
    r"行政处罚决定书|不予行政处罚|不予处罚决定|撤销立案|撤案通知|结案通知|结案告知|终止调查|调查终结|撤销调查|不再调查|免予处罚"
)
UNFINISHED = re.compile(
    "未收到|尚未|不能确定|事先告知|未取得|被立案|新增立案|再次立案|拟作出|拟处罚|听证"
)
LEGIT = re.compile(
    r"^(?:证监立案字?|调查通字|调查字|立通字|稽查通字|稽查字|立案编号|证调字|处罚字|罚字|罚告字)\d{5,12}$"
)


def contract():
    meta = read(ROOT / "evidence_contract.json")
    assert meta["sha"] == digest(POLICY) and meta["events"] == digest(
        ROOT / "additional.csv"
    )
    assert meta["catalog"] == digest(papers.FOLDER / "references.json")
    return meta


def key(x):
    return x["code"], x["opened"], x["title"].strip()


def evidence():
    """Check the issuer, dates, reference pages and source bytes of every individually reviewed pair."""
    from . import other_issuers

    other_issuers.other()
    catalog = {**read(other_issuers.PAPERS), **read(papers.FOLDER / "references.json")}
    reviewed = read(MANUAL)
    assert len({key(x) for x in reviewed}) == len(reviewed)
    files = {}
    for item in reviewed:
        for role, url, date in (
            ("start", item["opening_source"], item["opened"]),
            ("finish", item["source"], item["published"]),
        ):
            ident = Path(url).stem
            entry = catalog[ident]
            assert entry["url"] == url and entry["role"] == role
            assert entry["day"] == date and entry["code"] == item["code"]
            assert (
                papers.PUBLIC.fullmatch(url)
                and item["opened"] < item["published"] <= union.CURRENT
            )
            doc = dc.pages(ident)
            p = 1 if role == "start" else item["page"]
            assert item["basis"].strip() and len(doc) >= p >= 1
            # For an image-only filing require the exact inspected PDF, page and identification.
            if not doc[p - 1].strip():
                assert role == "start" and item["opening_scan"]["page"] == p
                assert item["opening_scan"]["identification"].strip()
                assert digest(dc.TEMP / (ident + ".pdf")) == item["opening_scan"]["sha"]
            if "reference" in item:
                text = doc[p - 1] if role == "finish" else "".join(doc[:2])
                assert item["reference"] in unicodedata.normalize("NFKC", text)
            original = dc.TEMP / (ident + ".pdf")
            expected = entry.get("local_sha")
            sha = digest(original) if original.exists() else expected
            assert sha and len(sha) == 64 and (not expected or expected == sha)
            files[ident] = dict(
                url=url, sha256=sha, pages=digest(dc.TEMP / (ident + ".json"))
            )
    return dict(n=len(reviewed), pdfs=len(files), manual=digest(MANUAL), files=files)


def proof():
    contract()
    reviewed = evidence()
    put(ROOT / "reviewed_pairs.json", reviewed)
    history = pd.read_csv(
        ec.DIR / "cases_verified/instruments.csv", dtype=str, keep_default_na=False
    )
    assert (
        digest(ec.DIR / "cases_verified/instruments.csv")
        == read(ROOT / "summary.json")["reviewed"]
    )
    verified = {row.key: row for row in history[history.action.eq("结束")].itertuples()}
    references = read(papers.FOLDER / "references.json")
    filings = pd.read_csv(ROOT / "additional.csv", dtype=str, keep_default_na=False)
    active = {(r.code, r.url): r for r in filings.itertuples() if r.url}
    decisions = defaultdict(dict)
    manual = {key(x) for x in read(MANUAL)}
    decoded = {}
    for item in read(papers.FOLDER / "leads_references.json"):
        start, finish = item["opening"], item["source"]
        opened, closed = references[start], references[finish]
        if opened["day"] < "20150101" or closed.get("local_key") not in verified:
            continue
        if (opened["code"], opened["url"]) not in active or not item["number"]:
            continue
        r = active[opened["code"], opened["url"]]
        earlier = verified[closed["local_key"]]
        if (r.code, r.day, r.title) in manual or r.party == "其他":
            continue
        if earlier.party not in {r.party, "共同"} or earlier.evidence == "待确认":
            continue
        if not FINAL.search(earlier.title) or UNFINISHED.search(earlier.title):
            continue
        assert (
            earlier.disclosed == closed["day"]
            and r.day == opened["day"]
            and r.day < earlier.disclosed
        )
        assert r.code == earlier.code == closed["code"] and earlier.url == closed["url"]
        for aid in (start, finish):
            if aid not in decoded:
                decoded[aid] = dc.tokens(aid, references[aid]["day"])
        a, b = decoded[start], decoded[finish]
        dates = sorted(
            d
            for d in (set(a["dates"]) | {r.day}) & set(b["dates"])
            if "19900101" <= d <= r.day
        )
        if not dates:
            continue
        initial = {v for v in a["ids"] if LEGIT.fullmatch(v)}
        final = {v for v in b["ids"] if LEGIT.fullmatch(v)}
        if (
            not initial
            or not initial <= final
            or not set(a["ids"]) <= set(b["ids"])
            or not b["verifiable"]
        ):
            continue
        shared = sorted(initial, key=lambda v: (a["ids"][v], v))
        assert set(item["number"]) >= initial
        p = b["ids"][shared[0]]
        page_top = a["ids"][shared[0]]
        if page_top > 2 or p > 3:
            continue
        original = dc.TEMP / (start + ".pdf")
        if not original.is_file():
            continue
        row = dict(
            code=r.code,
            opened=r.day,
            title=r.title,
            party=r.party,
            opening_source=r.url,
            opening_page=page_top,
            opening_sha=digest(original),
            published=earlier.disclosed,
            source=earlier.url,
            sha=earlier.sha,
            closing_title=earlier.title,
            page=p,
            numbers=shared,
            corroborating_dates=dates,
            corroboration_pages=sorted({b["dates"][d] for d in dates}),
            basis="案号与关联日期一致，决定已在原项目核实为结束，按披露次日停止该条附加屏蔽。",
        )
        decisions[key(row)][finish] = row
    matched = [
        next(iter(d.values())) for _, d in sorted(decisions.items()) if len(d) == 1
    ]
    ambiguous = sum(len(v) > 1 for v in decisions.values())
    for x in matched:
        assert validate(x)
    FILE.write_text(
        json.dumps(matched, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    result = dict(
        n=len(matched),
        symbols=len({v["code"] for v in matched}),
        ambiguous=ambiguous,
        sha=digest(FILE),
        policy=digest(POLICY),
        manual=digest(MANUAL),
        source=digest(papers.FOLDER / "leads_references.json"),
    )
    put(ROOT / "matched.json", result)
    print(result, flush=True)


def validate(x):
    return bool(
        x["numbers"]
        and x["corroborating_dates"]
        and all(LEGIT.fullmatch(k) for k in x["numbers"])
        and x["party"] in {"公司", "股东", "共同"}
        and x["opened"] < x["published"] <= union.CURRENT
        and x["page"] >= 1
        and x["opening_page"] >= 1
        and len(x["opening_sha"]) == len(x["sha"]) == 64
        and FINAL.search(x["closing_title"])
        and not UNFINISHED.search(x["closing_title"])
        and papers.PUBLIC.fullmatch(x["source"])
        and papers.PUBLIC.fullmatch(x["opening_source"])
    )


def approved():
    contract()
    m = read(ROOT / "matched.json")
    assert (
        m["sha"] == digest(FILE)
        and m["manual"] == digest(MANUAL)
        and m["policy"] == digest(POLICY)
    )
    lines = read(FILE)
    assert m["n"] == len(lines) and all(validate(x) for x in lines)
    return lines


if __name__ == "__main__":
    proof()

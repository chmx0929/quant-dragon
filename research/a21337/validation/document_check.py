"""Find primary document links to review. No automatic resolution of a case."""

from __future__ import annotations

import argparse
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

import pandas as pd

from . import paper_catalog as paper
from .data import read, put

TEMP = Path("tmp/pdfs/market_validation_20261217")
DATE = re.compile(r"((?:19|20)\d{2})年(\d{1,2})月(\d{1,2})日")
NUMBER = re.compile(
    r"(?:证监立案字?|稽查通字|调查通字|立通字|调查字|稽查字|证调字|立查字|查通字|立案编号|立案告知书编号|调查通知书编号|处罚字|罚字|罚告字)\d{3,13}"
)
CRITERIA = re.compile("立案|调查|被查|受查|接受.*?稽查|事先告知|证监会|证券监督|稽查局")
DECISION = re.compile(
    "行政处罚决定|不予行政处罚|不予处罚决定|撤销立案|撤案通知|结案|终止调查|调查终结|调查处理结论|撤销调查|不再调查|免予处罚"
)
NOTICE = re.compile("处罚事先|事先告知|拟处罚|听证告知|尚未收到.*?决定书")
DOCNO = re.compile(r"(?:公告编号|公告号)[临字]*((?:19|20)\d{2})([0-9]{2,4})")


def normal(text):
    return re.sub(
        r"[\s〔〕（）《》「」\[\]()【】号、，。:第：‐—/\-]",
        "",
        unicodedata.normalize("NFKC", text),
    )


def pages(k):
    path = TEMP / (k + ".json")
    return read(path) if path.is_file() else []


def tokens(key, day):
    raw = pages(key)
    ids = {}
    dates = {}
    refs = {}
    for page, text in enumerate(raw[:5], 1):
        clean = normal(text)
        for match in NUMBER.finditer(clean):
            ids.setdefault(match.group(), page)
        for m in DOCNO.finditer(clean):
            refs.setdefault(m[1] + "-" + m[2], page)
        for m in DATE.finditer(clean):
            if int(m[2]) not in range(1, 13) or int(m[3]) not in range(1, 32):
                continue
            d = f"{m[1]}{int(m[2]):02d}{int(m[3]):02d}"
            if CRITERIA.search(clean[max(0, m.start() - 80) : m.end() + 115]):
                dates.setdefault(d, page)
    return dict(
        aid=key,
        ids=ids,
        dates=dates,
        refs=refs,
        day=day,
        verifiable=bool(raw and DECISION.search("".join(raw[:3]))),
    )


def hints(opened, ended):
    doc = {**opened["dates"], opened["day"]: 1}

    def common(k):
        return sorted(set(opened[k]) & set(ended[k]))

    same_ids = common("ids")
    common_day = sorted(set(doc) & set(ended["dates"]))
    common_ref = common("refs")
    if not (same_ids or common_day or common_ref):
        return
    score = (
        8 * bool(same_ids)
        + 4 * bool(common_ref)
        + 2 * (opened["day"] in common_day)
        + min(2, len(common_day))
    )
    hit = (
        [ended["ids"][i] for i in same_ids]
        + [ended["refs"][i] for i in common_ref]
        + [ended["dates"][i] for i in common_day]
    )
    return dict(
        rank=score, page=hit[0], number=same_ids, reference=common_ref, dates=common_day
    )


def analyse(stage):
    papers = read(paper.FOLDER / (stage + ".json"))
    current = read(Path(__file__).with_name("prior_clearance.json"))
    done = {Path(x["opening_source"]).stem for x in current if x.get("opening_source")}
    info = defaultdict(list)
    accepted = defaultdict(list)
    entries = []
    for key, x in papers.items():
        chk = tokens(key, x["day"])
        if x["role"] == "start":
            info[x["code"]].append(chk)
        elif chk["verifiable"]:
            accepted[x["code"]].append(chk)
    for code, events in sorted(info.items()):
        for item in sorted(events, key=lambda x: x["day"]):
            aid = item["aid"]
            if aid in done:
                continue
            for receipt in accepted[code]:
                source = receipt["aid"]
                if receipt["day"] <= item["day"] or source == aid:
                    continue
                h = hints(item, receipt)
                if h:
                    entries.append(
                        dict(
                            code=code,
                            opened=item["day"],
                            published=receipt["day"],
                            opening=aid,
                            source=source,
                            **h,
                        )
                    )
    entries.sort(key=lambda z: (-z["rank"], z["code"], z["opened"], z["published"]))
    put(paper.FOLDER / ("leads_" + stage + ".json"), entries)
    view = pd.DataFrame(entries)
    if len(view):
        print(
            len(view),
            "links",
            view.opening.nunique(),
            "starts",
            view.source.nunique(),
            "final notices",
            flush=True,
        )
        print(view.groupby(view["rank"].ge(8)).opening.nunique().to_dict())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--partial", action="store_true")
    p.add_argument("--other", action="store_true")
    args = p.parse_args()
    analyse("other" if args.other else "candidates" if args.partial else "references")

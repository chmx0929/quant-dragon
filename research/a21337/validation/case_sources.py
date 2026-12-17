"""Collect public notice identifiers to check possible resolution of specific historical events.

This file never marks an issue resolved. Decisions require the corresponding
issuer, opening event and supporting public document, separately recorded.
"""

from __future__ import annotations
import argparse
import re
from time import monotonic, sleep

import pandas as pd
from online.a21337 import provider as src, risk
from research.p01.business_grid.discovery import pool
from . import old_notices as prior, issuer_check
from .data import read, put, digest

HOME = prior.HOME / "review_sources"
MATCH = re.compile("调查|处罚|稽查|撤案|撤销立案|立案|结案|免予|豁免|行政监管")
CLEAR = re.compile(
    "稽查结果|调查结果|调查结论|处罚决定|免[于予]处罚|不予处罚|行政处罚|结案|终止调查|调查终结|撤销立案|撤案"
)
IRRELEVANT = re.compile(
    "土地|海关|环保|环境|生态|处罚事先|拟行政|行政处罚告知|行政处罚.*听证|未受.*处罚|近.年|调查问卷|追诉"
)


def cases(d):
    found = []
    for date, time, title in d["titles"]:
        if risk.categorise(title) == "case" or pool.case_kind(title, True) == 1:
            found.append((date, title))
    return sorted(set(found))


class Source(issuer_check.Loader):
    def search(self, code, first, last):
        data = self.fetch(
            "anns_d",
            "ts_code,ann_date,title,url,rec_time",
            ts_code=code,
            start_date=first,
            end_date=last,
            limit=1800,
        )
        assert data.ts_code.eq(code).all() and data.ann_date.between(first, last).all()
        if len(data) < 1800:
            return data.loc[data.title.str.contains(MATCH, na=False)]
        middle = src.add(first, (src.date(last) - src.date(first)).days // 2)
        assert first <= middle < last
        return pd.concat(
            [
                self.search(code, first, middle),
                self.search(code, src.add(middle, 1), last),
            ]
        )


def fetch(delay):
    loader = Source(delay)
    start = monotonic()
    selected = 0
    for path in sorted((prior.HOME / "past").glob("*.json")):
        old = read(path)
        code = old["code"]
        prior_cases = cases(old)
        if not prior_cases:
            continue
        selected += 1
        dest = HOME / (code + ".json")
        if dest.exists():
            assert read(dest)["source"] == digest(path)
            continue
        try:
            data = loader.search(code, prior_cases[0][0], "20261216").fillna("")
            assert not data.empty
        except (AssertionError, ValueError) as error:
            print("gap", code, type(error).__name__, flush=True)
            sleep(1.0)
            continue
        entries = []
        for x in data.itertuples():
            link = x.url
            if link.startswith("http://static.cninfo.com.cn/"):
                link = link.replace("http://", "https://", 1)
            entries.append((x.ann_date, x.rec_time, x.title, link))
        put(
            dest,
            dict(
                code=code,
                source=digest(path),
                queries=prior_cases,
                entries=sorted(set(entries)),
            ),
        )
        if selected % 30 == 0:
            print(selected, loader.calls, round(monotonic() - start, 1), flush=True)
    print("companies", selected, "new requests", loader.calls, flush=True)


def inventory():
    records = []
    ids = []
    for path in sorted(HOME.glob("*.json")):
        d = read(path)
        for date, stamp, title, url in d["entries"]:
            likely = bool(CLEAR.search(title) and not IRRELEVANT.search(title))
            opening = [v for v in d["queries"] if v[0] == date and v[1] == title]
            records.append([d["code"], date, stamp, title, url, likely, bool(opening)])
        ids.append(d["code"])
    frame = pd.DataFrame(
        records, columns=["code", "day", "stamp", "title", "url", "review", "opening"]
    )
    frame.to_csv(prior.HOME / "review.csv", index=False)
    flag = frame[frame.review.eq(True)]
    print(len(ids), len(frame), flag.code.nunique(), len(flag), flush=True)
    return frame


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--fetch", action="store_true")
    cli.add_argument("--gap", type=float, default=0.85)
    args = cli.parse_args()
    if args.fetch:
        fetch(args.gap)
    inventory()

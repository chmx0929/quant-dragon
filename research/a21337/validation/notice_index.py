"""Reconcile historical coverage against CNINFO's public announcement title search.

Only public metadata for candidate regulatory matters and release announcements
are retained. This source never authorises a purchase or closes a case.
"""

from __future__ import annotations

import argparse
import html
import re
from datetime import datetime
from time import monotonic, sleep

import pandas as pd
import requests

from online.a21337 import provider as src, risk
from research.p01.business_grid.discovery import pool
from .data import ARTIFACTS, OUT, read, put, digest

HOME = ARTIFACTS / "cninfo"
FIRST = "19900101"
LATEST = "20261216"
ENDPOINT = "https://www.cninfo.com.cn/new/hisAnnouncement/query"
URL = "https://static.cninfo.com.cn/"
KEYS = {
    "case": (
        "立案",
        "调查通知",
        "行政处罚事先告知",
        "拟行政处罚",
        "立案稽查",
        "调查通知书",
    ),
    "proof": (
        "行政处罚决定书",
        "结案通知",
        "终止调查",
        "不予行政处罚",
        "调查终结",
        "撤销立案",
    ),
    "release": (
        "限售股份上市流通",
        "解除限售",
        "解锁条件",
        "授予完成",
        "限售股上市流通",
        "限售股解禁",
        "授予登记完成",
    ),
}


def compact(title):
    return re.sub(r"\s+", "", html.unescape(re.sub("</?em>", "", title, flags=re.I)))


def period(day):
    return datetime.strptime(day, "%Y%m%d").strftime("%Y-%m-%d")


def ranges(typ):
    if typ != "release":
        yield FIRST, "20041231"
    for y in range(
        2005 if typ != "release" else 2009, 2027 if typ != "release" else 2019
    ):
        yield str(y) + "0101", min(str(y) + "1231", LATEST)


def category(s):
    if s in ("case", "unlock", "review"):
        return s
    return ""


class Archive:
    def __init__(self, gap):
        self.gap = max(gap, 1.0)
        self.last = 0
        self.calls = 0
        self.files = {}
        self.started = monotonic()

    def query(self, start, end, key, page):
        fields = dict(
            pageNum=str(page),
            pageSize="30",
            column="szse",
            tabName="fulltext",
            plate="",
            stock="",
            searchkey=key,
            secid="",
            category="",
            trade="",
            seDate=period(start) + "~" + period(end),
            sortName="",
            sortType="",
            isHLtitle="true",
        )
        for attempt in range(3):
            sleep(max(0.0, self.last + self.gap - monotonic()))
            self.last = monotonic()
            self.calls += 1
            try:
                reply = requests.post(ENDPOINT, data=fields, timeout=20)
                reply.raise_for_status()
                result = reply.json()
                if isinstance(result.get("totalRecordNum"), int):
                    return result
            except requests.RequestException as error:
                if error.response is not None and error.response.status_code in (
                    401,
                    403,
                    429,
                ):
                    raise
                if attempt == 2:
                    raise
            sleep(4 + attempt * 5)
        raise RuntimeError("CNINFO title search unavailable")

    def block(self, key, start, end, fetch):
        records = []
        expected = None
        for page in range(1, 101):
            file = (
                HOME / "title" / key / (start + "_" + end + "_" + str(page) + ".json")
            )
            if not file.exists() and fetch:
                reply = self.query(start, end, key, page)
                items = reply.get("announcements") or []
                rows = []
                for row in items:
                    code = str(row["secCode"])
                    d = datetime.fromtimestamp(
                        int(row["announcementTime"]) / 1000, src.SH
                    ).strftime("%Y%m%d")
                    assert start <= d <= end
                    title = compact(row["announcementTitle"])
                    ref = str(row.get("adjunctUrl") or "")
                    symbol = code + (".SH" if code.startswith("6") else ".SZ")
                    sector = row.get("pageColumn") or ""
                    if not risk.MAIN.fullmatch(symbol) or sector in ("BJB", "BJ"):
                        continue
                    if not title:
                        continue
                    rows.append(
                        [symbol, d, sector, title, str(row["announcementId"]), ref]
                    )
                put(
                    file,
                    dict(
                        start=start,
                        end=end,
                        query=key,
                        page=page,
                        total=reply["totalRecordNum"],
                        count=len(items),
                        more=bool(reply["hasMore"]),
                        rows=rows,
                    ),
                )
            block = read(file)
            assert (block["start"], block["end"], block["query"], block["page"]) == (
                start,
                end,
                key,
                page,
            )
            assert block["count"] <= 30 and block["total"] >= block["count"] >= len(
                block["rows"]
            )
            self.files[file.relative_to(HOME).as_posix()] = digest(file)
            if expected is None:
                expected = block["total"]
            assert expected == block["total"]
            if page == 1 and expected > 2700:
                midpoint = src.add(start, (src.date(end) - src.date(start)).days // 2)
                assert start <= midpoint < end
                return self.block(key, start, midpoint, fetch) + self.block(
                    key, src.add(midpoint, 1), end, fetch
                )
            records.extend(block["rows"])
            if not block["more"]:
                assert 30 * (page - 1) + block["count"] == expected, (
                    key,
                    start,
                    end,
                    page,
                    block["count"],
                    expected,
                )
                return records
            assert block["count"] == 30
        raise ValueError("incomplete announcement pages")


def collect(typ, fetch=False, gap=1.1):
    from pathlib import Path

    audit = read(OUT / "notice_contract.json")
    assert audit["sha"] == digest(Path(__file__).parent / "DISCLOSURE_AUDIT.md")
    service = Archive(gap)
    records = []
    for first, last in ranges(typ):
        for key in KEYS[typ]:
            records.extend(service.block(key, first, last, fetch))
        print(
            typ,
            first,
            len(records),
            service.calls,
            round(monotonic() - service.started, 1),
            flush=True,
        )
    frame = pd.DataFrame(
        records, columns=["code", "date", "venue", "title", "aid", "file"]
    ).drop_duplicates()

    def cls(title):
        one = risk.categorise(title)
        if one:
            return category(one)
        return {1: "case", -1: "review"}.get(pool.case_kind(title, True), "")

    frame["kind"] = frame.title.map(cls)
    frame = frame.sort_values(["code", "date", "title", "aid"]).reset_index(drop=True)
    path = HOME / (typ + ".csv")
    if fetch:
        frame.to_csv(path, index=False)
    manifest = dict(
        rows=len(frame),
        by_kind=frame.kind.value_counts().to_dict(),
        dates=frame.date.nunique(),
        venues=frame.venue.value_counts().to_dict(),
        sha=digest(path),
        files=service.files,
    )
    if fetch:
        put(HOME / (typ + ".json"), manifest)
    else:
        assert read(HOME / (typ + ".json")) == manifest
    print(typ, manifest["by_kind"], manifest["venues"], flush=True)


def load(typ):
    path = HOME / (typ + ".csv")
    meta = read(HOME / (typ + ".json"))
    assert meta["sha"] == digest(path)
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    assert len(frame) == meta["rows"]
    return frame


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("type", choices=KEYS)
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--gap", type=float, default=1.1)
    args = p.parse_args()
    collect(args.type, args.fetch, args.gap)

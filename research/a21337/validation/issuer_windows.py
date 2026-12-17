"""Independent disclosure audit for each simulated order, including vetoed and missed bids.

The current exchange code to organisation mapping is used only to find historical
publications, never as a listing, survival or eligibility filter. Today's download
must not be used to rewrite yesterday's known information.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import re
import time

import pandas as pd
import requests

from online.a21337 import disclosure, provider as src, risk
from . import notice_index as cn
from .data import OUT, read, put, digest

ROOT = cn.HOME / "order_review"
ORGS = cn.HOME / "org_lookup.json"
CANDIDATE = re.compile(
    "立案|调查|行政处罚|解除限售|解禁|解锁|限售股|上市流通|授予登记|限售期满|限制性股票.{0,10}完成"
)


def lookup():
    q = requests.get("https://www.cninfo.com.cn/new/data/szse_stock.json", timeout=20)
    q.raise_for_status()
    org = {
        item["code"]: item["orgId"]
        for item in q.json()["stockList"]
        if item["code"].startswith(("60", "00"))
    }
    assert len(org) > 3000
    put(ORGS, org)


class Review:
    def __init__(self, gap):
        self.last = 0
        self.gap = max(1.25, gap)
        self.session = requests.Session()

    def page(self, start, day, code, organisation, number):
        fields = dict(
            pageNum=str(number),
            pageSize="30",
            column="szse",
            tabName="fulltext",
            plate="",
            stock=code + "," + organisation,
            searchkey="",
            secid="",
            category="",
            trade="",
            seDate=cn.period(start) + "~" + cn.period(day),
            sortName="",
            sortType="",
            isHLtitle="true",
        )
        for i in range(3):
            time.sleep(max(0, self.last + self.gap - time.monotonic()))
            self.last = time.monotonic()
            try:
                q = self.session.post(cn.ENDPOINT, data=fields, timeout=25)
                q.raise_for_status()
                reply = q.json()
                if isinstance(reply.get("totalRecordNum"), int):
                    return reply
            except requests.RequestException as e:
                if e.response is not None and 400 <= e.response.status_code < 500:
                    raise
                if i == 2:
                    raise
            time.sleep(4 + 4 * i)
        raise RuntimeError("No public announcement metadata returned")

    def evidence(self, symbol, day, org):
        start = src.add(day, -60)
        code = symbol[:6]
        rows = []
        expected = None
        for page in range(1, 30):
            resp = self.page(start, day, code, org, page)
            if expected is None:
                expected = resp["totalRecordNum"]
            assert expected == resp["totalRecordNum"]
            batch = resp.get("announcements") or []
            for item in batch:
                assert str(item["secCode"]) == code and str(item["orgId"]) == org
                date = datetime.fromtimestamp(
                    int(item["announcementTime"]) / 1000, src.SH
                ).strftime("%Y%m%d")
                assert start <= date <= day
                title = cn.compact(item["announcementTitle"])
                aid = str(item["announcementId"])
                rows.append(
                    dict(
                        date=date, aid=aid, title=title, file=item.get("adjunctUrl", "")
                    )
                )
            if not resp["hasMore"]:
                assert (
                    len(rows) == expected
                    and len(set(item["aid"] for item in rows)) == expected
                )
                relevant = [
                    row
                    for row in rows
                    if CANDIDATE.search(row["title"])
                    or risk.categorise(row["title"])
                    or disclosure.additional(row["title"])
                ]
                return dict(
                    code=symbol,
                    day=day,
                    start=start,
                    count=len(rows),
                    ids=[row["aid"] for row in rows],
                    items=relevant,
                )
            assert len(batch) == 30
        raise ValueError("Announcement review incomplete")


def run(fetch, gap):
    if not ORGS.exists() and fetch:
        lookup()
    orgs = read(ORGS)
    service = Review(gap)
    from .stock_path import orders

    # 保守估价可能更早触发退出，两个账户后续的可买日并不完全相同。
    books = [orders(OUT / "release_results" / folder) for folder in ("earlier", "")]
    current = pd.concat(books, ignore_index=True).rename(columns={"entry": "day"})
    inventory = (
        current.assign(bought=current.buy.gt(0))
        .groupby(["day", "code"], as_index=False)
        .bought.max()
        .sort_values("day")
    )
    assert not inventory.duplicated(["day", "code"]).any()
    assert not inventory.empty
    files = {}
    notices = []
    missing = total = 0
    for row in inventory.itertuples(index=False):
        name = ROOT / "items" / (row.day + "_" + row.code + ".json")
        if not name.exists() and fetch:
            put(name, service.evidence(row.code, row.day, orgs[row.code[:6]]))
        doc = read(name)
        assert (
            doc["day"] == row.day
            and doc["code"] == row.code
            and doc["start"] == src.add(row.day, -60)
        )
        files[name.name] = digest(name)
        total += doc["count"]
        missing += int(doc["count"] == 0)
        for item in doc["items"]:
            title = item["title"]
            notices.append(
                dict(
                    order=row.day,
                    code=row.code,
                    bought=row.bought,
                    kind=risk.categorise(title),
                    vesting=disclosure.additional(title),
                    cancelled=disclosure.only_cancelled(title),
                    **item,
                )
            )
        if len(files) % 20 == 0:
            print(len(files), len(inventory), total, missing, len(notices), flush=True)
    frame = pd.DataFrame(notices)
    dest = ROOT / "titles.csv"
    frame.to_csv(dest, index=False)
    meta = dict(
        inputs=len(files),
        bought=int(inventory.bought.sum()),
        quotes=total,
        empty=missing,
        flagged=len(frame),
        target_codes=inventory.code.nunique(),
        digest=digest(dest),
        lookup=digest(ORGS),
    )
    put(ROOT / "coverage.json", dict(**meta, files=files))
    papers = {
        item.aid: dict(
            code=item.code, role="verify", day=item.date, url=cn.URL + item.file
        )
        for item in frame.itertuples()
    }
    put(cn.HOME / "papers/order_windows.json", papers)
    print(meta)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--gap", type=float, default=1.42)
    args = p.parse_args()
    run(args.fetch, args.gap)

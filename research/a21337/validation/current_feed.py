"""Audit the disclosure boundary and unknown titles before the first new plan.

A fresh issuer calendar covering all main-board symbols up to 2026-12-16
identifies pending vesting titles which the older event list did not classify.
No live snapshots are updated by this audit.
"""

from __future__ import annotations

import argparse
from time import monotonic, sleep

import pandas as pd
from online.a21337 import risk, provider as src
from .data import OUT, digest, put, read


ROOT = OUT / "supplement/handoff"
START = "20260901"
STOP = "20261216"
FIELDS = "ts_code,ann_date,title,rec_time,url"


class Throttled:
    def __init__(self):
        self.pro = src.client()
        self.previous = 0.0

    def anns_d(self, **kw):
        sleep(max(0, self.previous + 1.02 - monotonic()))
        self.previous = monotonic()
        return self.pro.anns_d(**kw)


def inventory(fetch):
    pro = Throttled() if fetch else None
    day = START
    manifest = {}
    rows = []
    total = 0
    while day <= STOP:
        file = ROOT / "daily" / (day + ".json")
        if not file.exists() and fetch:
            df = risk.pages(pro, "anns_d", FIELDS, ann_date=day)
            assert df.ann_date.eq(day).all()
            keep = []
            for r in df.fillna("").itertuples():
                if risk.MAIN.fullmatch(r.ts_code) and (
                    risk.categorise(r.title) or risk.live_category(r.title)
                ):
                    keep.append([r.ts_code, r.ann_date, r.title, r.rec_time, r.url])
            put(file, dict(day=day, n=len(df), records=sorted(keep)))
        q = read(file)
        manifest[day] = digest(file)
        assert q["day"] == day and q["n"] >= len(q["records"])
        total += q["n"]
        rows += q["records"]
        if day.endswith("01"):
            print(day, total, len(rows), flush=True)
        day = src.add(day, 1)
    frame = pd.DataFrame(
        rows, columns=["code", "day", "title", "publication", "url"]
    ).drop_duplicates()
    frame["previous"] = frame.title.map(risk.categorise)
    frame["current"] = frame.title.map(risk.live_category)
    diff = frame[frame.previous.ne(frame.current)]
    frame.to_csv(ROOT / "checked.csv", index=False)
    diff.to_csv(ROOT / "changed.csv", index=False)
    meta = dict(
        start=START,
        stop=STOP,
        n=total,
        records=len(frame),
        revised=len(diff),
        days=manifest,
        changes=digest(ROOT / "changed.csv"),
        retained=digest(ROOT / "checked.csv"),
    )
    if fetch:
        put(ROOT / "manifest.json", meta)
    else:
        assert meta == read(ROOT / "manifest.json")
    print(total, len(frame), len(diff), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    inventory(p.parse_args().fetch)

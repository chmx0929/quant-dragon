"""Independent issuer-by-issuer notice, lock-up and auction checks for the incumbent signals.

Uses Tushare by issuer rather than by announcement calendar day. No fetched record feeds the
frozen order list. Surprises are reported explicitly, including closed cases needing review.
"""

from __future__ import annotations
import argparse
from collections import defaultdict
from time import sleep, monotonic

import numpy as np
import pandas as pd

from online.a21337 import risk, provider as src, prints
from research.p01.business_grid.discovery import pool, strict
from . import baseline as b, offers
from .data import read, put, digest, tape, END

ROOT = b.ROOT / "source"
FIRST = "20050101"


def names(a, s):
    dates = defaultdict(set)
    for signal in np.flatnonzero(s[0][0, :-1, 0] >= 0):
        j = s[0][0, signal, 0]
        dates[str(a.codes[j])].add(int(signal + 1))
    return {k: sorted(v) for k, v in sorted(dates.items())}


class Loader:
    def __init__(self, gap):
        self.api = src.client()
        self.last = 0.0
        self.gap = gap
        self.calls = 0

    def fetch(self, name, fields, **kw):
        sleep(max(0.0, self.gap + self.last - monotonic()))
        self.last = monotonic()
        self.calls += 1
        return src.query(self.api, name, fields, optional=True, **kw)

    def news(self, code, first, last):
        frame = self.fetch(
            "anns_d",
            "ts_code,ann_date,title,rec_time",
            ts_code=code,
            start_date=first,
            end_date=last,
            limit=1900,
        )
        assert (
            frame.ts_code.eq(code).all() and frame.ann_date.between(first, last).all()
        )
        if len(frame) >= 1900:
            half = src.add(first, (src.date(last) - src.date(first)).days // 2)
            assert first <= half < last
            return pd.concat(
                [self.news(code, first, half), self.news(code, src.add(half, 1), last)],
                ignore_index=True,
            )
        return frame

    def scan(self, code, first, last, *, extended=False):
        file = ROOT / "issuer" / (code + ".json")
        if file.exists():
            old = read(file)
            assert old["code"] == code and old["first"] == first and old["last"] == last
            return
        all_news = self.news(code, FIRST, last)
        assert not all_news.empty
        news = []
        for row in all_news.fillna("").itertuples():
            notice = (
                risk.live_category(row.title)
                if extended
                else risk.categorise(row.title)
            )
            if not notice and pool.case_kind(row.title, True) > 0:
                notice = "case"
            if notice:
                news.append([row.ann_date, row.rec_time, notice, str(row.title)])
        end = src.add(last, 30)
        unlocks = self.fetch(
            "share_float",
            "ts_code,ann_date,float_date",
            ts_code=code,
            start_date=first,
            end_date=end,
        )
        assert (
            len(unlocks) < 5000
            and unlocks.ts_code.eq(code).all()
            and unlocks.float_date.between(first, end).all()
        )
        events = (
            unlocks[["ann_date", "float_date"]]
            .drop_duplicates()
            .fillna("")
            .values.tolist()
        )
        put(
            file,
            dict(
                code=code,
                first=first,
                last=last,
                notices=len(all_news),
                flags=news,
                releases=events,
            ),
        )

    def observations(self, d):
        file = ROOT / "observations" / (d + ".json")
        if file.exists():
            assert read(file)["day"] == d
            return
        special = self.fetch("stock_st", "ts_code,trade_date", trade_date=d)
        assert (
            0 < len(special) < 900
            and special.trade_date.eq(d).all()
            and special.ts_code.is_unique
        )
        suspended = self.fetch(
            "suspend_d",
            "ts_code,trade_date,suspend_timing",
            trade_date=d,
            suspend_type="S",
        )
        assert len(suspended) < 3000 and suspended.trade_date.eq(d).all()
        from engine.v7_limits import halted_at

        halted = [
            code
            for code, rows in suspended.groupby("ts_code")
            if halted_at(rows.suspend_timing.fillna("").astype(str).to_list(), "09:30")
        ]
        query = "stk_auction" if d >= "20250116" else "stk_auction_o"
        name = "price" if query == "stk_auction" else "open"
        data = self.fetch(
            query, "ts_code,trade_date," + name + ",vol,amount", trade_date=d
        )
        assert (
            1400 < len(data) < 8000
            and data.ts_code.is_unique
            and data.trade_date.eq(d).all()
        )
        # Historical close and risk are evaluated separately. A missing match loses price improvement.
        raw = data[data.ts_code.str.fullmatch(risk.MAIN)][
            ["ts_code", name, "vol", "amount"]
        ].fillna(0.0)
        put(
            file,
            dict(
                day=d,
                st=sorted(special.ts_code.tolist()),
                halt=sorted(halted),
                source=query,
                opening=raw.values.tolist(),
            ),
        )


def relevant(a, s):
    dates = defaultdict(set)
    for code, times in names(a, s).items():
        j = int(a.codes.searchsorted(code))
        for t in times:
            dates[int(t)].add(j)
            dates[int(t - 1)].add(j)
    for start in (b.START, b.OFFICIAL, b.COMMON, b.RECENT):
        _, orders = b.run(a, s, start)
        for row in orders:
            j = int(row[2])
            if row[10]:
                for d in range(int(row[8]) + 1, int(row[10]) + 1):
                    dates[d].add(j)
    return dict(sorted(dates.items()))


def fetch(gap):
    a = offers.proxy(tape(END), earlier=True)
    s = b.inputs(a)
    loader = Loader(gap)
    symbols = names(a, s)
    dates = relevant(a, s)
    print("issuer scope", len(symbols), len(dates), flush=True)
    failed = []
    start = monotonic()
    for mode in ("issuer", "observations"):
        manifest = {}
        for i, key in enumerate(symbols if mode == "issuer" else dates):
            label = key if mode == "issuer" else a.days[key]
            try:
                if mode == "issuer":
                    ix = symbols[key]
                    loader.scan(key, str(a.days[ix[0]]), str(a.days[ix[-1]]))
                else:
                    loader.observations(label)
                manifest[label] = digest(ROOT / mode / (label + ".json"))
            except (ValueError, KeyError, TypeError, AssertionError) as exc:
                print("gap", mode, label, type(exc).__name__, flush=True)
                failed.append((mode, label))
                if len(failed) > 8:
                    raise
            if i % 60 == 0:
                print(
                    mode,
                    i,
                    loader.calls,
                    len(failed),
                    round(monotonic() - start, 1),
                    flush=True,
                )
        put(ROOT / (mode + ".json"), manifest)
    assert not failed, failed


def review(a, s):
    signals = names(a, s)
    hashes = read(ROOT / "issuer.json")
    history = []
    for code, ids in signals.items():
        path = ROOT / "issuer" / (code + ".json")
        assert digest(path) == hashes[code]
        rec = read(path)
        for t in ids:
            d = str(a.days[t])
            notes = []
            for ann, stamp, kind, title in rec["flags"]:
                when = strict.morning(ann, stamp)
                if when <= d:
                    notes.append((when, ann, kind, title))
            cases = sorted(v for v in notes if v[2] in ("case", "review"))
            item = cases[-1] if cases else ("", "", "", "")
            events = sorted(
                (ann, f) for ann, f in rec["releases"] if d <= f <= src.add(d, 30)
            )
            known = [v for v in events if v[0] and v[0] < d]
            headlines = [
                r for r in notes if r[2] == "unlock" and r[0] >= src.add(d, -60)
            ]
            j = a.codes.searchsorted(code)
            history.append(
                dict(
                    day=d,
                    code=code,
                    fresh_case=item[2] == "case",
                    case_event=item[3],
                    event_day=item[0],
                    any_cases=sum(v[2] == "case" for v in cases),
                    detected=len(known),
                    float_exists=len(events),
                    unknown=sum(not v[0] or v[0] >= d for v in events),
                    float_events=str(events) if events else "",
                    headline_count=len(headlines),
                    allowed=bool(a.allowed[t, j]),
                )
            )
    dates = relevant(a, s)
    status_hash = read(ROOT / "observations.json")
    obs = []
    for t, js in dates.items():
        d = a.days[t]
        path = ROOT / "observations" / (d + ".json")
        assert digest(path) == status_hash[d]
        info = read(path)
        stocks = a.codes[np.asarray(sorted(js))]
        frame = (
            pd.DataFrame(info["opening"], columns=["code", "price", "vol", "amount"])
            .set_index("code")
            .reindex(stocks)
        )
        op = pd.DataFrame(
            dict(open=a.open[t, a.codes.searchsorted(stocks)] / 100), index=stocks
        )
        verified = set(prints.matched(op, frame))
        for j in js:
            code = a.codes[j]
            obs.append(
                dict(
                    day=d,
                    code=code,
                    st=code in info["st"],
                    halted=code in info["halt"],
                    source=info["source"],
                    matched=code in verified,
                    saved=bool(a.auction[t, j]),
                    print_fen=round(frame.price[code] * 100)
                    if pd.notna(frame.price[code])
                    else 0,
                    opening=int(a.open[t, j]),
                )
            )
    data = pd.DataFrame(history).merge(
        pd.DataFrame(obs), on=["day", "code"], validate="one_to_one"
    )
    data.to_csv(ROOT / "issuer_check.csv", index=False)
    pd.DataFrame(obs).to_csv(ROOT / "observations.csv", index=False)
    summary = {}
    for start in (b.START, b.OFFICIAL, b.COMMON, b.RECENT):
        _, r = b.run(a, s, start)
        filled = r[r[:, 7] > 0]
        frame = pd.DataFrame(
            dict(
                code=a.codes[filled[:, 2].astype(int)],
                day=a.days[filled[:, 1].astype(int)],
            )
        )
        z = frame.merge(data, on=["code", "day"], validate="one_to_one")
        assert len(z) == len(filled)
        summary[start] = dict(
            n=len(z),
            **{
                k: int((z[k] > 0).sum())
                for k in [
                    "st",
                    "halted",
                    "fresh_case",
                    "any_cases",
                    "detected",
                    "float_exists",
                    "unknown",
                    "headline_count",
                ]
            },
            changed_proof=int((z.matched != z.saved).sum()),
        )
        z.to_csv(ROOT / (start + "_bought.csv"), index=False)
    put(ROOT / "summary.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--fetch", action="store_true")
    cli.add_argument("--gap", type=float, default=0.95)
    args = cli.parse_args()
    if args.fetch:
        fetch(args.gap)
    data = offers.proxy(tape(END), earlier=True)
    review(data, b.inputs(data))

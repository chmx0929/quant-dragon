"""Verify the final trade list with issuer-specific filings and fresh opening records.

The second data pull audits orders determined previously. It cannot substitute
a new candidate after an intraday observation or change the held stock.
"""

from __future__ import annotations
import argparse
from collections import defaultdict
from copy import copy
from unittest.mock import patch

import pandas as pd
from online.a21337 import provider as src, prints
from . import aligned, baseline as b, issuer_check as check, verified_orders as current
from . import (
    evidence as ev,
    distant_test,
    distant_source,
    distant_panel,
    vintage_review,
    sizing,
)
from .data import END, read, put, digest
from . import historical_unlock

FIRST = "19900101"


def context(early):
    if early:
        a = vintage_review.apply(aligned.earlier())
        s = sizing.adjust(
            a, distant_test.inputs(a, distant_panel.START), sizing.method()
        )
        return a, s, [distant_panel.START], distant_source.END, current.ROOT / "earlier"
    a, s = current.formal()
    return a, s, current.MAIN, END, current.ROOT


def scope(a, s, starts, end):
    buys = defaultdict(set)
    status = defaultdict(set)
    activities = defaultdict(set)
    for start in starts:
        _, rows = b.run(a, s, start, end)
        for line in rows:
            signal, t, j, _, _, _, _, paid, trigger, _, exit_at = map(int, line[:11])
            code = str(a.codes[j])
            buys[code].add(t)
            status[signal].add(code)
            status[t].add(code)
            activities[t, code].add("buy" if paid else "not_filled")
            if trigger:
                for k in range(trigger + 1, exit_at + 1 if exit_at else a.n):
                    status[k].add(code)
                    activities[k, code].add("sell" if exit_at == k else "defer")
    return buys, status, activities


def files(a, buys, status, location, fetch=False, delay=0.95):
    target = location / "verification"
    original = check.ROOT
    available = read(original / "observations.json")
    loader = check.Loader(delay) if fetch else None
    docs, days = {}, {}
    with patch.object(check, "ROOT", target), patch.object(check, "FIRST", FIRST):
        for k, (code, ids) in enumerate(sorted(buys.items())):
            path = target / "issuer" / (code + ".json")
            first, last = map(str, (a.days[min(ids)], a.days[max(ids)]))
            if not path.exists() and fetch:
                loader.scan(code, first, last, extended=True)
            v = read(path)
            assert v["first"] == first and v["last"] == last
            docs[code] = digest(path)
            if k % 30 == 0:
                print("disclosures", k, len(buys), flush=True)
        for k, t in enumerate(sorted(status)):
            d = str(a.days[t])
            if d in available:
                path = original / "observations" / (d + ".json")
                assert available[d] == digest(path)
            else:
                path = target / "observations" / (d + ".json")
                if not path.exists() and fetch:
                    loader.observations(d)
            assert read(path)["day"] == d
            days[d] = dict(reused=d in available, sha=digest(path))
            if k % 75 == 0:
                print("prices", k, len(status), flush=True)
    manifest = dict(issuers=docs, prices=days)
    if fetch:
        put(target / "index.json", manifest)
    else:
        assert read(target / "index.json") == manifest
    return target, manifest


def verify(a, s, starts, end, location, fetch=False, delay=0.95):
    books, dates, activities = scope(a, s, starts, end)
    root, source = files(a, books, dates, location, fetch, delay)
    issues = []
    for code, idxs in sorted(books.items()):
        raw = read(root / "issuer" / (code + ".json"))
        for t in sorted(idxs):
            day = str(a.days[t])
            releases = [
                (ann, unlock)
                for ann, unlock in raw["releases"]
                if day <= unlock <= src.add(day, 30)
            ]
            known = [v for v in releases if v[0] and v[0] < day]
            news = sorted(
                set(
                    (check.strict.morning(ann, stamp), ann, tag, title)
                    for ann, stamp, tag, title in raw["flags"]
                    if check.strict.morning(ann, stamp) <= day
                )
            )
            events = [q for q in news if q[2] in ("case", "review")]
            notices = [
                q for q in news if q[2] == "unlock" and q[0] >= src.add(day, -60)
            ]
            issues.append(
                dict(
                    day=day,
                    code=code,
                    bought="buy" in activities[t, code],
                    cases=len([e for e in events if e[2] == "case"]),
                    check_history=bool(events and events[-1][2] == "case"),
                    latest_case=events[-1][3] if events else "",
                    latest_date=events[-1][1] if events else "",
                    releases=len(known),
                    later_release=len(releases) - len(known),
                    unlock_title=len(notices),
                    latest_unlock=notices[-1][3] if notices else "",
                    date_unlock=notices[-1][1] if notices else "",
                )
            )
    comparison = []
    alternative = copy(a)
    alternative.auction = a.auction.copy()
    for t in sorted(dates):
        d = str(a.days[t])
        base = check.ROOT if source["prices"][d]["reused"] else root
        info = read(base / "observations" / (d + ".json"))
        frame = pd.DataFrame(
            info["opening"], columns=["code", "price", "vol", "amount"]
        ).set_index("code")
        idx = sorted(dates[t])
        quote = pd.DataFrame(
            dict(open=a.open[t, a.codes.searchsorted(idx)] / 100), index=idx
        )
        proof = set(prints.matched(quote, frame))
        for symbol in idx:
            j = int(a.codes.searchsorted(symbol))
            tasks = activities.get((t, symbol), set())
            verified = symbol in proof
            comparison.append(
                dict(
                    day=d,
                    code=symbol,
                    action=",".join(sorted(tasks)),
                    st=symbol in info["st"],
                    halted=symbol in info["halt"],
                    endpoint=info["source"],
                    archive=bool(a.auction[t, j]),
                    verified=verified,
                    supported=verified == a.auction[t, j],
                    reference=int(a.ref[t, j]),
                    opening=int(a.open[t, j]),
                    observed=round(float(frame.price[symbol]) * 100)
                    if symbol in frame.index
                    else 0,
                )
            )
            if tasks:
                alternative.auction[t, j] = verified
    market = pd.DataFrame(comparison)
    news = pd.DataFrame(issues).merge(market, on=["code", "day"], validate="one_to_one")
    news.to_csv(root / "notices.csv", index=False)
    market.to_csv(root / "checks.csv", index=False)
    entry = news[news.bought]
    exits = market[market.action.eq("sell")]
    meta = dict(
        codes=len(books),
        days=len(dates),
        unique_entries=len(entry),
        checks=len(market),
        flags={
            k: int((entry[k] > 0).sum())
            for k in [
                "st",
                "halted",
                "releases",
                "cases",
                "check_history",
                "later_release",
                "unlock_title",
            ]
        },
        strict_disputes=int(
            (
                ~market.supported
                & market.action.isin(["buy", "sell"])
                & market.day.ge("20250116")
            ).sum()
        ),
        proxy_disputes=int(
            (
                ~market.supported
                & market.action.isin(["buy", "sell"])
                & market.day.lt("20250116")
            ).sum()
        ),
        sold_halted=int(exits.halted.sum()),
        summary={},
    )
    for start in starts:
        df, _ = b.run(alternative, s, start, end)
        meta["summary"][start] = ev.summary(df)
    meta["cn_unlock"] = historical_unlock.audit(root)
    put(root / "summary.json", meta)
    print({k: v for k, v in meta.items() if k != "summary"}, flush=True)
    assert not (
        entry.st.any()
        or entry.halted.any()
        or entry.releases.any()
        or exits.halted.any()
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    p.add_argument("--older", action="store_true")
    p.add_argument("--gap", type=float, default=0.95)
    args = p.parse_args()
    verify(*context(args.older), args.fetch, args.gap)

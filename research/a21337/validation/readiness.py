"""Nine late snapshots for operational checks. Dates after 12/04 do not enter model selection."""

from __future__ import annotations

import argparse
from time import sleep
import numpy as np
import pandas as pd

from online.a21337 import provider as src, prints
from . import auction, tail
from .data import END, STORE, OUT, read, digest, put, tape

ROOT = tail.ROOT / "rehearsal"


def inputs():
    cal, frames = tail.extra_history(False)
    master = pd.read_parquet(src.CACHE / "snapshot" / tail.LAST / "master.parquet")
    master["name"] = master.index
    return cal, frames, master


def fetch():
    dates, _, _, _ = tail.masks()
    _, frames, _ = inputs()
    pro = src.client()
    for day in dates:
        path = ROOT / "auction" / (day + ".json")
        limit_file = ROOT / "breadth" / (day + ".parquet")
        if not limit_file.exists():
            data = src.one_day(pro, str(day), "limit_list_d")
            limit_file.parent.mkdir(exist_ok=True, parents=True)
            data.to_parquet(limit_file)
            print(day, "limit_list_d", len(data), flush=True)
            sleep(0.8)
        if path.exists() and read(path)["source"] == "stk_auction":
            continue
        block = prints.collect(pro, day, frames[day])
        print(day, block["source"], len(block["matched"]), flush=True)
        put(path, block)
        sleep(0.8)


def run():
    from numba import set_num_threads
    from threadpoolctl import threadpool_limits
    from online.a21337 import model, portfolio as pf, preopen, checks, archive
    from config import a21337 as cfg
    from ..tuned2026 import model as research_model

    set_num_threads(6)
    dates, symbols, close, morning = tail.masks()
    cal, frames, master = inputs()
    codes = np.load(STORE / "codes.npy")
    days = cal["sessions"]
    assert dates[0] == END and dates[-1] == tail.LAST
    a = tape(END)
    m = a.market.iloc[-1]
    branch, gate = research_model.branch(
        dict(
            above20=m.above20,
            advance=m.advance,
            market_vol=m.market_vol,
            sentiment=m.score,
            limit_up=m["count"],
        )
    )
    j = research_model.rank(a.features[-1], a.eligible[-1], branch)[0] if gate else -1
    expected = (str(a.codes[j]) if j >= 0 else "", branch.buy, gate)
    official = read(auction.DIRECTORY / "index.json")
    book = pf.empty()
    last = None
    rows = []
    with threadpool_limits(limits=4, user_api="blas"):
        for k, day in enumerate(dates):
            day = str(day)
            t = days.index(day)
            today = frames[day]
            prices = {d: frames[d] for d in days[t - 95 : t + 1]}
            prior = days[t - 1]
            nxt = days[t + 1] if t + 1 < len(days) else cal["next"]
            c = dict(day=day, previous=prior, next=nxt, sessions=days[: t + 1])
            events = []
            if last is not None:
                file = auction.DIRECTORY / (day + ".npz")
                assert digest(file) == official["hashes"][day]
                with np.load(file) as z:
                    assert z["day"].item() == day
                    limits = pd.DataFrame(
                        z["refs"] / 100,
                        index=codes,
                        columns=["pre_close", "up_limit", "down_limit"],
                    )
                st = today[today.st]
                halted = today[today.halted].assign(suspend_timing="")
                blocked = {q: ["当日风险"] for q in symbols[morning[k]]}
                ds = [
                    preopen.order_check(o, day, master, st, limits, halted, blocked)
                    for o in last["orders"]
                ]
                exits = preopen.exit_checks(book["positions"], limits, halted)
                receipt = dict(
                    signal_day=prior,
                    branch=last["branch"],
                    date=day,
                    previous=prior,
                    previous_sha256=last["sha256"],
                    approved=any(x["approved"] for x in ds),
                    has_buy=any(x["approved"] for x in ds),
                    code=last["code"],
                    account=book,
                    has_sell=last["has_sell"],
                    exits=exits,
                    decisions=ds,
                )
                checks.receipt(last, receipt)
                proof = read(ROOT / "auction" / (day + ".json"))
                prints.verify(proof, day, today)
                book, events = pf.reconcile(
                    day, last, receipt, today, matched=proof["matched"]
                )
            breadth = pd.read_parquet(ROOT / "breadth" / (day + ".parquet"))
            p = model.build(c, prices, master, breadth)
            blocked = symbols[close[k]]
            plan = model.decide(p, blocked, book)
            if k == 0 and cfg.STATUS == "active":
                assert (plan["code"], plan["side"], plan["market_gate"]) == expected, (
                    day,
                    plan["code"],
                    expected,
                )
            if day == tail.LAST:
                assert (
                    p.market["sentiment"],
                    p.market["limit_up"],
                    plan["market_gate"],
                ) == (19, 32, False)
            last = dict(date=day, next_day=nxt, signal_day=day, account=book, **plan)
            if day == cfg.PREVIOUS_DAY:
                # The bridge date is sealed under v1. This replay must not stand in for it.
                assert book == checks.state(archive.handoff(src.LIVE))
                assert not (last["has_buy"] or last["has_sell"])
            else:
                checks.state(last)
            last["sha256"] = archive.hash_record(last)
            row = dict(
                day=day,
                signal=last["code"],
                valid=int(p.valid.sum()),
                eligible=plan["funnel_counts"]["allowed"],
                branch=plan["side"],
                gate=plan["market_gate"],
                score=p.market["sentiment"],
                up=p.market["limit_up"],
                events=[e["kind"] for e in events],
                held=len(book["positions"]),
                exits=book["closed"],
            )
            rows.append(row)
            print(row, flush=True)
    put(
        OUT / "rehearsal.json",
        dict(end=tail.LAST, dates=rows, counts=len(rows), no_live_records=True),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--fetch", action="store_true")
    args = cli.parse_args()
    if args.fetch:
        fetch()
    else:
        run()

"""Compare production orders, account, T+1 and closing decisions with the sealed research path.

The historical risk snapshot is supplied as a veto mask. Only the code and the
reference/limit fields may enter a morning order. Historical name labels are
never required. The separate cutoff reconstruction audits the feature panel.
"""

from __future__ import annotations

from collections import Counter
import argparse
import numpy as np
import pandas as pd

from config import a21337 as cfg
from online.a21337 import checks, model, preopen, archive, portfolio as pf
from . import baseline as b, sizing, offers, execution as ex, ladder, reconcile
from .data import tape, OUT, END, put, digest


def morning(a, t, jmap, master, last):
    """Recreate the morning interface from the historical status masks and raw daily bounds."""
    today = str(a.days[t])
    book = last["account"]
    due = [x for x in book["positions"] if x["exit_reason"]]
    decisions, exits = [], []
    if last["orders"] or due:
        row = (last["orders"] or due)[0]
        symbol = row["code"]
        j = jmap[symbol]
        official = a.references[t, j]
        limits = pd.DataFrame(
            [[a.ref[t, j] / 100, a.floor[t, j] / 100, a.ceil[t, j] / 100]],
            index=[symbol],
            columns=["pre_close", "down_limit", "up_limit"],
        )
        if not official:
            limits = limits.iloc[:0]
        st = pd.DataFrame()
        halt = pd.DataFrame()
        if hasattr(a, "special") and a.special[t, j]:
            st = pd.DataFrame(index=[symbol])
        if hasattr(a, "halted") and a.halted[t, j]:
            halt = pd.DataFrame(dict(suspend_timing=[""]), index=[symbol])
        if last["orders"]:
            blocked = (
                {} if a.allowed[t, j] else {symbol: ["历史晨间风险或无可执行状态"]}
            )
            decisions = [
                preopen.order_check(row, today, master, st, limits, halt, blocked)
            ]
        else:
            exits = preopen.exit_checks(due, limits, halt)
    ok = any(v["approved"] for v in decisions)
    record = dict(
        date=today,
        signal_day=last["date"],
        previous=last["date"],
        previous_sha256=last["sha256"],
        account=book,
        branch=last["branch"],
        code=last["code"],
        decisions=decisions,
        exits=exits,
        approved=ok,
        has_buy=ok,
        has_sell=last["has_sell"],
    )
    checks.receipt(last, record)
    return record


def review(a, signal, market, start, end):
    assert cfg.STATUS == "active" and cfg.CAPITAL_SHA == digest(sizing.FILE)
    assert sizing.method() == "fixed_" + str(cfg.BUDGET_BP)
    _, expected, ledger = ladder.run(a, *signal[:3], start, end, ex.RANGE, True, b.SALE)
    _, _, lo, hi = ex.period(a, start, end)
    code_map = {str(code): j for j, code in enumerate(a.codes)}
    master = pd.DataFrame(
        dict(name=a.codes, list_date="19900101", delist_date=""), index=a.codes
    )
    counts = Counter()
    book = pf.empty()
    buys = []
    sells = []
    last = None
    worst = 0.0
    for t in range(lo, hi):
        day = str(a.days[t])
        following = str(a.days[t + 1]) if t + 1 < a.n else "20991231"
        if last is not None:
            receipt = morning(a, t, code_map, master, last)
            active = {v["code"] for v in book["positions"]}
            active.update(v["code"] for v in receipt["decisions"] if v["approved"])
            ticks = {}
            for code in active:
                j = code_map[code]
                tick = reconcile.tick(a, t, j)
                tick.update(auction=bool(a.auction[t, j]))
                ticks[code] = tick
            book, events = pf.settle(day, last, receipt, ticks)
            for action in events:
                counts[action["kind"]] += 1
                if action["kind"] == "模型买入":
                    assert action["signal"] < day
                    buys.append(
                        (t, code_map[action["code"]], round(action["price"] * 100))
                    )
                if action["kind"] == "模型卖出":
                    assert action["entry_day"] <= action["signal"] < day
                    sells.append((t, code_map[action["code"]], action["gain"]))
        row = market.iloc[t]
        m = dict(
            above20=float(row.above20),
            advance=float(row.advance),
            market_vol=float(row.market_vol),
            sentiment=int(row.score),
            limit_up=int(row["count"]),
        )
        p = model.Panel(day, a.codes, a.codes, a.features[t], a.valid[t], None, m)
        blocked = a.codes[a.valid[t] & ~a.eligible[t]]
        bad = model.price_conflicts(
            p, a.ref[t], a.low[t], a.high[t], a.floor[t], a.ceil[t]
        )
        if bad:
            counts["price_conflict_days"] += 1
        plan = model.decide(p, blocked, book, conflicts=bad)
        assert plan["side"] == signal[3][t] and plan["market_gate"] == signal[1][0, t]
        j = int(signal[0][0, t, 0])
        predicted = str(a.codes[j]) if j >= 0 and not book["positions"] else ""
        assert plan["code"] == predicted, (day, predicted, plan["code"])
        if predicted:
            counts["signals"] += 1
            assert plan["orders"][0]["branch"] == plan["branch"]
            assert (
                abs(plan["orders"][0]["budget"] / book["nav"] - cfg.BUDGET_BP / 10000)
                < 1.0e-12
            )
        if book["positions"] and book["positions"][0]["branch"] != plan["branch"]:
            counts["regime_changed_during_hold"] += 1
        last = dict(date=day, next_day=following, signal_day=day, account=book, **plan)
        checks.state(last)
        last["sha256"] = archive.hash_record(last)
        actual = np.array(
            [
                book["nav"],
                book["cash"],
                len(book["positions"]),
                book["closed"],
                book["won"],
                t if predicted else -1,
                len(buys),
                book["drawdown"],
            ]
        )
        diff = float(np.max(abs(actual - expected[t - lo])))
        assert diff < 1.0e-8, (day, actual, expected[t - lo])
        worst = max(diff, worst)
    assert buys == [(int(r[1]), int(r[2]), int(r[7])) for r in ledger if r[7] > 0]
    assert np.allclose(
        sells,
        [(int(r[10]), int(r[2]), r[11]) for r in ledger if r[10] > 0],
        atol=1.0e-10,
        rtol=1.0e-10,
    )
    result = dict(
        start=a.days[lo],
        end=a.days[hi - 1],
        days=hi - lo,
        events=dict(counts),
        max_error=worst,
        final_nav=book["nav"],
        closed=book["closed"],
        won=book["won"],
        dd=book["max_drawdown"],
        source="dated panels and veto masks",
        fingerprint=cfg.FINGERPRINT,
    )
    print(result, flush=True)
    return result


def run():
    a = offers.proxy(tape(END), earlier=True)
    s = sizing.adjust(a, b.inputs(a), sizing.method())
    market = b.history(a)
    out = {
        d: review(a, s, market, d, END)
        for d in [b.START, b.OFFICIAL, b.COMMON, b.RECENT]
    }
    put(OUT / "production_path.json", out)


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    run()

"""Independent portfolio reconciliation from dated orders to daily NAV and per-lot PnL."""

from __future__ import annotations

import numpy as np

from online.a21337 import portfolio as pf
from . import execution as ex, ladder
from .data import DEV


def tick(a, t, j):
    return dict(
        open=int(a.open[t, j]),
        high=int(a.high[t, j]),
        low=int(a.low[t, j]),
        pre_close=int(a.ref[t, j]),
        up_limit=int(a.ceil[t, j]),
        down_limit=int(a.floor[t, j]),
        close=int(round(100 * float(a.features[t, j, 8]))) if a.open[t, j] > 0 else 0,
        traded=bool(a.open[t, j] > 0),
        halted=bool(
            a.open[t, j] <= 0
            or (a.floor[t, j] < a.open[t, j] <= a.ceil[t, j] and not a.sale[t, j])
        ),
        st=bool(not a.valid[t, j] and not a.allowed[t, j]),
        factor=float(a.factor[t, j]),
    )


def decision(a, t, j, order):
    approved = bool(a.allowed[t, j])
    z = dict(
        code=order["code"],
        approved=approved,
        reasons=[] if approved else ["风险或停牌"],
    )
    if approved:
        lower, upper, ref = int(a.floor[t, j]), int(a.ceil[t, j]), int(a.ref[t, j])
        if not (0 < lower < ref < upper < 9999900):
            return dict(z, approved=False, reasons=["无有效价格边界"])
        price = pf.limit_price(ref, lower, upper, order["cap_bp"])
        z.update(reference_fen=ref, limit_fen=price, floor_fen=lower, ceiling_fen=upper)
    return z


def exit_decision(a, t, j, position):
    lo, hi, ref = int(a.floor[t, j]), int(a.ceil[t, j]), int(a.ref[t, j])
    approved = 0 < lo < ref < hi < 9999900 and (
        not hasattr(a, "references") or a.references[t, j]
    )
    result = dict(
        code=position["code"], entry_day=position["entry_day"], submit=approved
    )
    if approved:
        target = ladder.offer(
            ref,
            lo,
            hi,
            position["cost"],
            position["mark"],
            position["failed_exits"],
            np.array(position["offer"], np.int32),
        )
        result.update(floor_fen=lo, ceiling_fen=hi, reference_fen=ref, limit_fen=target)
    return result


def replay(
    a,
    p,
    g,
    config,
    start="20200101",
    end=DEV,
    observer=None,
    offer=(0, 0, 0, 0),
    mode=ex.DAY,
):
    # Only the independent reference run receives a pre-formed schedule.
    assert mode in (ex.DAY, ex.RANGE)
    st, expected, ledger = ladder.run(
        a, p, g, config, start, end, mode, log=True, exits=offer
    )
    config = np.asarray(config, dtype=int).reshape(-1, 10)
    _, _, lo, hi = ex.period(a, start, end)
    codes = {str(code): j for j, code in enumerate(a.codes)}
    last = dict(
        # A new account at the very first observation has no prior signal.
        # Negative indexing here would feed the last panel date to the start check.
        date=a.days[lo - 1] if lo else "",
        next_day=a.days[lo],
        account=pf.empty(),
        orders=[],
        has_buy=False,
        has_sell=False,
    )
    mismatch = 0.0
    buys = []
    exits = []
    for t in range(lo, hi):
        day = str(a.days[t])
        orders = last["orders"]
        receipt = dict(
            date=day,
            signal_day=last["date"],
            exits=[
                exit_decision(a, t, codes[v["code"]], v)
                for v in last["account"]["positions"]
                if v["exit_reason"]
            ],
            decisions=[decision(a, t, codes[o["code"]], o) for o in orders],
        )
        owned = {p["code"] for p in last["account"]["positions"]}
        relevant = owned | {b["code"] for b in receipt["decisions"] if b["approved"]}
        ticks = {code: tick(a, t, codes[code]) for code in relevant}
        for symbol, info in ticks.items():
            info["auction"] = bool(
                mode == ex.DAY
                or a.days[t] < getattr(a, "auction_start", "20250116")
                or a.auction[t, codes[symbol]]
            )
        book, events = pf.settle(day, last, receipt, ticks)
        for event in events:
            c = event["code"]
            if event["kind"] == "模型买入":
                buys.append((t, codes[c], round(event["price"] * 100)))
            if event["kind"] == "模型卖出":
                exits.append((t, codes[c], event["gain"]))
        active = pf.validate(book)
        rank, gate, k, cap, hold, trail, take, stop, slices, portion = config[
            t if len(config) > 1 else 0
        ]
        budget = pf.budget(book, k, slices, portion)
        selected = []
        if budget > 0 and g[gate, t]:
            for j in p[rank, t, :k]:
                if j < 0:
                    continue
                code = str(a.codes[j])
                if code in active:
                    continue
                assert a.eligible[t, j]
                selected.append(
                    dict(
                        code=code,
                        name=code,
                        branch="replay",
                        budget=budget,
                        cap_bp=int(cap),
                        exit=[int(v) for v in (hold, trail, take, stop)],
                        offer=list(offer),
                    )
                )
        if observer is not None:
            observer(t, book, selected)
        next_day = a.days[t + 1] if t + 1 < a.n else ""
        last = dict(
            date=day,
            next_day=next_day,
            account=book,
            orders=selected,
            has_buy=bool(selected),
            has_sell=any(q["exit_reason"] for q in book["positions"]),
        )
        observed = np.array(
            [
                book["nav"],
                book["cash"],
                len(active),
                book["closed"],
                book["won"],
                t if selected else -1,
                len(buys),
                book["drawdown"],
            ]
        )
        diff = np.max(abs(observed - expected[t - lo]))
        assert diff < 1.0e-8, (day, observed, expected[t - lo])
        mismatch = max(mismatch, float(diff))
    trades = [(int(r[1]), int(r[2]), int(r[7])) for r in ledger if r[7] > 0]
    sales = sorted((int(r[10]), int(r[2]), float(r[11])) for r in ledger if r[10] > 0)
    assert buys == trades and np.allclose(
        sorted(exits), sales, rtol=1.0e-10, atol=1.0e-10
    )
    return dict(days=hi - lo, bought=len(buys), exits=len(exits), max_error=mismatch)


if __name__ == "__main__":
    from .data import tape, put, OUT
    from . import campaign

    dataset = tape()
    specs, picks, gn, gates = campaign.inputs(dataset, "rules")
    runs = []
    for m, key, k, c, h, s in [
        ("other", "turnshock", 3, -100, 1, 2),
        ("hot", "stable", 6, 0, 3, 0),
        ("safe", "tiny", 10, 250, 5, 6),
        ("trend", "fast", 1, -150, 3, 0),
    ]:
        rows = [specs.index([m, key]), gn.index("all"), k, c, h, 3, 6, 5, s, 10000]
        for offer in ((0, 0, 0, 0), (1, -75, 1, 0), (2, 200, 3, 75)):
            runs.append(replay(dataset, picks, gates, rows, offer=offer))
            print(runs[-1], flush=True)
    put(OUT / "ledger_dev.json", runs)

"""Portfolio evidence under a single locked recipe. The test period starts with cash."""

from __future__ import annotations


import numpy as np
import pandas as pd

from . import lock, offers, execution as ex, ladder, shortlist
from .data import OUT, PREV, END, tape, put

DEST = OUT / "evaluation"
TRIAL = "20240101"
COMMON = "20220101"
FIRST = "20200101"
RANDOM = 20261217
MODE = ex.RANGE


def route(policy):
    return np.array(shortlist.parameters(policy, 0, 0), np.int32)


def frame(days, logs):
    nav = logs[:, 0]
    returns = np.diff(np.log(np.r_[1.0, nav]))
    n, w = np.diff(np.vstack((np.zeros((1, 2)), logs[:, 3:5])), axis=0).T
    dd = 1 - nav / np.maximum.accumulate(np.r_[1.0, nav])[1:]
    assert np.allclose(dd, logs[:, 7]) and (w <= n).all()
    return pd.DataFrame(
        dict(
            day=days,
            nav=nav,
            cash=logs[:, 1],
            hold=logs[:, 2].astype(int),
            raised=(logs[:, 5] >= 0),
            entries=np.diff(np.r_[0, logs[:, 6]]).astype(int),
            logret=returns,
            dd=dd,
            closed=n.astype(int),
            won=w.astype(int),
        )
    )


def drawdown(logret):
    arr = np.cumsum(np.r_[0.0, logret])
    losses = 1.0 - np.exp(arr - np.maximum.accumulate(arr))
    trough = int(np.argmax(losses))
    peak = int(np.argmax(arr[: trough + 1]))
    above = np.flatnonzero(arr[trough:] >= arr[peak] - 1.0e-12)
    return float(losses[trough]), peak, trough, int(trough + above[0]) if len(above) else -1


def summary(df):
    logs = df.logret.to_numpy()
    total = logs.sum()
    days = df.day.to_numpy()
    dd, peak, bottom, recovered = drawdown(logs)
    n = int(df.closed.sum())
    wins = int(df.won.sum())
    fields = dict(
        begin=days[0],
        end=days[-1],
        trading_days=len(df),
        n=n,
        w=wins,
        rate=wins / n if n else None,
        gain=np.expm1(total),
        dd=dd,
        log_cagr_242=total * 242 / len(df),
        end_held=int(df.hold.iloc[-1]) if "hold" in df else None,
        peak=days[peak - 1] if peak else "initial",
        trough=days[bottom - 1] if bottom else "",
        recovery=days[recovered - 1] if recovered > 0 else "",
        holding_days=int((df.hold > 0).sum()) if "hold" in df else None,
        profitable_days=int((logs > 1.0e-10).sum()),
        losing_days=int((logs < -1.0e-10).sum()),
        worst_day=np.expm1(logs.min()),
        best_day=np.expm1(logs.max()),
    )
    if "entries" in df:
        fields.update(
            entry_days=int((df.entries > 0).sum()),
            buys=int(df.entries.sum()),
            mean_close_exposure=float((1 - df.cash / df.nav).mean()),
        )
    return fields


def annual(df):
    return {y: summary(c) for y, c in df.groupby(df.day.str.slice(0, 4))}


def concentration(df):
    logs = df.logret.to_numpy()
    q = df.groupby(df.day.str.slice(0, 6)).logret.sum()
    total = logs.sum()
    top = np.sort(logs[logs > 0])[::-1]
    out = {f"drop_best_{i}_days": np.expm1(total - top[:i].sum()) for i in (1, 3, 5, 10, 20)}
    out.update(
        max_month=q.idxmax(),
        min_month=q.idxmin(),
        positive_months=int((q > 1.0e-12).sum()),
        months=len(q),
        flat_months=int((abs(q) < 1.0e-12).sum()),
        best_month=np.expm1(q.max()),
        worst_month=np.expm1(q.min()),
        drop_best_month=np.expm1(total - max(0.0, q.max())),
        drop_best_quarter=np.expm1(total - max(0.0, q.rolling(3).sum().max())),
        best5_log_share=top[:5].sum() / total if total > 0 else None,
    )
    return out


def bootstrap(df, block=20, reps=4000, other=None):
    """Circular moving block bootstrap. Days, not the legs of a basket, are resampled."""
    rng = np.random.default_rng(RANDOM + block)
    arr = df[["logret", "closed", "won"]].to_numpy()
    n = len(arr)
    if other is not None:
        assert np.array_equal(other.day, df.day)
        arr = np.column_stack((arr, other[["logret", "closed", "won"]].to_numpy()))

    def calculate(logs, closed, won):
        path = np.column_stack((np.zeros(len(logs)), np.cumsum(logs, axis=1)))
        dd = (1.0 - np.exp(path - np.maximum.accumulate(path, axis=1))).max(axis=1)
        rate = won.sum(axis=1) / np.maximum(closed.sum(axis=1), 1)
        return np.column_stack((np.expm1(path[:, -1]), rate, dd, path[:, -1] * 242 / n))

    chunks = []
    for start in range(0, reps, 200):
        count = min(reps - start, 200)
        offsets = rng.integers(0, n, size=(count, (n - 1) // block + 1))
        indices = ((offsets[:, :, None] + np.arange(block)) % n).reshape(count, -1)[:, :n]
        sampled = arr[indices]
        scores = calculate(*np.moveaxis(sampled[:, :, :3], 2, 0))
        if other is not None:
            scores -= calculate(*np.moveaxis(sampled[:, :, 3:], 2, 0))
        chunks.append(scores)
    data = np.vstack(chunks)
    return dict(
        block=block,
        replicates=reps,
        **{
            k: dict(zip(("p05", "p50", "p95"), np.quantile(col, [0.05, 0.5, 0.95])))
            for k, col in zip(("gain", "rate", "dd", "annual_log"), data.T)
        },
        positive=float(np.mean(data[:, 0] > 0)),
    )


def simulate(a, ranks, gate, policy, start, mode=MODE, end=None):
    end = a.days[-1] if end is None else end
    st, log, rows = ladder.run(
        a, ranks[:1], gate[None], route(policy), start, end, mode, True, policy["ask"]
    )
    df = frame(a.days[(a.days >= start) & (a.days <= end)], log)
    assert abs(df.nav.iloc[-1] - st[5]) < 1.0e-8 and abs(df.dd.max() - st[6]) < 1.0e-8
    return df, rows


def ledger(a, orders, policy, mode=MODE):
    """Audit original (not adjusted) buy and sell prices, adjusted returns and chronological order."""
    output = []
    cfg = policy["ask"]
    for r in orders:
        i, t, j, slot, limit, op, low, paid, trigger, reason, sold = map(int, r[:11])
        assert i + 1 == t and a.eligible[i, j]
        row = dict(
            signal=a.days[i],
            entry=a.days[t],
            code=a.codes[j],
            slot=slot + 1,
            budget=r[12],
            limit=limit,
            opening=op,
            low=low,
            buy=paid,
            eligible_morning=bool(a.allowed[t, j]),
            morning_ref=a.ref[t, j],
            opening_supported=bool(a.auction[t, j]),
            price=a.features[i, j, 8],
            market_cap=a.cap[i, j],
            amount=a.features[i, j, 7],
            peers=a.features[i, j, 24],
            trigger=a.days[trigger] if reason else "",
            reason=reason,
            exit=a.days[sold] if sold else "",
        )
        if paid:
            assert a.allowed[t, j] and 0 < low < limit < a.ceil[t, j] and low <= paid <= limit
            missing = mode == ex.RANGE and a.days[t] >= a.auction_start and not a.auction[t, j]
            expected = min(a.high[t, j] if missing else op, limit)
            assert paid == expected and paid >= a.floor[t, j]
            assert not reason or trigger >= t
            cost = paid * 0.01 * a.factor[t, j]
            intraday = a.mark[t, j] / cost
            row.update(
                holding_sessions=sold - t if sold else a.n - t,
                entry_at_open=paid == op,
                used=r[12] * paid / limit,
                entry_day_gain=intraday - 1,
            )
            if sold:
                assert reason and sold > trigger >= t
                px = cost * (1 + r[11])
                price = float(px * 100 / a.factor[sold, j]) if a.factor[sold, j] > 0 else None
                ask = ladder.offer(
                    a.ref[sold, j],
                    a.floor[sold, j],
                    a.ceil[sold, j],
                    cost,
                    a.mark[sold - 1, j],
                    sold - trigger - 1,
                    np.asarray(cfg, np.int32),
                )
                ordinary = (
                    a.open[sold, j] > 0 and a.floor[sold, j] > 0 and a.ceil[sold, j] > a.floor[sold, j]
                )
                if ordinary:
                    assert price is not None and price >= ask - 1.0e-6 and a.high[sold, j] > ask
                    assert price <= a.high[sold, j] + 1.0e-6 and price >= a.low[sold, j] - 1.0e-6
                    adverse = (
                        mode == ex.RANGE and a.days[sold] >= a.auction_start and not a.auction[sold, j]
                    )
                    ref_price = a.low[sold, j] if adverse else a.open[sold, j]
                    assert abs(max(ask, ref_price) - price) < 1.0e-6
                row.update(
                    ask=ask,
                    exit_price=price,
                    exit_open=a.open[sold, j],
                    gain=r[11],
                    exit_print=bool(a.auction[sold, j]),
                    extra_days=sold - trigger - 1,
                    exit_at_open=(price is not None and abs(a.open[sold, j] - price) < 1.0e-6),
                    exit_special=not ordinary,
                    post_entry_gain=(1 + r[11]) / intraday - 1,
                )
        output.append(row)
    return pd.DataFrame(output)


def trading(q, df):
    f = q[q.buy > 0].copy()
    done = f[f.exit != ""]
    if not len(done):
        return dict(n=0)
    contributions = done.used.to_numpy() * done.gain.to_numpy()
    return dict(
        placed=len(q),
        canceled=int((~q.eligible_morning).sum()),
        filled=len(f),
        closed=len(done),
        distinct=int(f.code.nunique()),
        maximum_per_code=int(f.code.value_counts().max()),
        signal_days=int(q.signal.nunique()),
        cash_improvement=float((f.budget - f.used).sum()),
        buy_above_limit_at_open=int((f.opening > f.limit).sum()),
        buy_equal_at_open=int((f.opening == f.limit).sum()),
        missing_opening_entry=int(((f.opening < f.limit) & ~f.opening_supported).sum()),
        missing_opening_exit=int(((done.exit_open > done.ask) & ~done.exit_print).sum()),
        full_day_after_open_sales=int((~done.exit_at_open).sum()),
        special_exits=int(done.exit_special.sum()),
        delayed=int((done.extra_days > 0).sum()),
        max_extra=int(done.extra_days.max()),
        holdings_mean=done.holding_sessions.mean(),
        best=done.gain.max(),
        worst=done.gain.min(),
        median_cap=f.market_cap.median(),
        min_cap=f.market_cap.min(),
        median_amount=f.amount.median(),
        entry_day_mean=done.entry_day_gain.mean(),
        post_day_mean=done.post_entry_gain.mean(),
        mean_trade=done.gain.mean(),
        median_trade=done.gain.median(),
        average_profit=done.loc[done.gain > 1.0e-11, "gain"].mean(),
        average_loss=done.loc[done.gain < -1.0e-11, "gain"].mean(),
        win_case=int((done.gain > 1.0e-11).sum()),
        net_closed_sum=contributions.sum(),
        median_peer_count=done.peers.median(),
    )


def summarize_path(df):
    return dict(
        total=summary(df),
        annual=annual(df),
        concentration=concentration(df),
        blocks=[bootstrap(df, n) for n in (5, 20, 60)],
    )


def report(start, record, a, p, g, dest):
    dest.mkdir(exist_ok=True, parents=True)
    df, orders = simulate(a, p, g, record, start)
    q = ledger(a, orders, record)
    q.to_csv(dest / "orders.csv", index=False)
    df.to_csv(dest / "daily.csv", index=False)
    result = summarize_path(df)
    result["trades"] = trading(q, df)
    assert result["trades"]["closed"] == result["total"]["n"]
    assert result["trades"]["win_case"] == result["total"]["w"]
    put(dest / "report.json", result)
    print(start, result["total"], flush=True)
    return result, df


def incumbent_replay(a, start):
    from . import incumbent

    dest = DEST / "comparison" / start
    dest.mkdir(exist_ok=True, parents=True)
    p, g, rows = incumbent.inputs(a)
    records = {}
    for key, mode in (
        ("day", ex.DAY),
        ("open", ex.OPEN),
        ("legacy", ex.OLD_OPEN),
        ("tick", ex.TICK),
        ("defer", ex.DEFER_FLOOR),
        ("range", ex.RANGE),
    ):
        st, nv, orders = ladder.run(a, p, g, rows, start, a.days[-1], mode, True)
        df = frame(a.days[a.days >= start], nv)
        df.to_csv(dest / (key + ".csv"), index=False)
        r = summarize_path(df)
        r["fills_at_later_price"] = int(np.sum((orders[:, 7] > 0) & (orders[:, 5] > orders[:, 4])))
        records[key] = r
    raw = pd.read_csv(PREV / "nav.csv", dtype={"day": str})
    raw = raw[raw.model.eq("tuned2026")].copy()
    raw["logret"] = np.diff(np.log(np.r_[1.0, raw.nav]))
    raw = raw[raw.day.between(start, a.days[-1])].copy()
    assert np.array_equal(raw.day, df.day)
    raw["nav"] = np.exp(raw.logret.cumsum())
    raw["closed"] = raw.n
    raw["won"] = raw.w
    raw.to_csv(dest / "original.csv", index=False)
    records["original"] = summarize_path(raw)
    if start == COMMON:
        assert records["original"]["total"]["n"] == records["legacy"]["total"]["n"]
        assert records["original"]["total"]["w"] == records["legacy"]["total"]["w"]
    put(dest / "report.json", records)
    print(
        start,
        "comparison",
        {k: [r["total"][v] for v in ("n", "w", "gain", "dd")] for k, r in records.items()},
        flush=True,
    )
    return records


def run():
    a = offers.proxy(tape(END))
    record, p, g, _, _ = lock.use(a)
    rows = []
    for start in (TRIAL, COMMON, FIRST):
        r, df = report(start, record, a, p, g, DEST / start)
        comparisons = incumbent_replay(a, start) if start != FIRST else {}
        for key, info in {"selected": r, **comparisons}.items():
            rows.extend(
                dict(model=key, beginning=start, year=y, **value)
                for y, value in {"all": info["total"], **info["annual"]}.items()
            )
        if start != FIRST:
            paired = {}
            for mode in ("range", "day", "original", "open"):
                prev = pd.read_csv(DEST / "comparison" / start / (mode + ".csv"), dtype={"day": str})
                paired[mode] = [bootstrap(df, n, other=prev) for n in (20, 60)]
            put(DEST / start / "paired.json", paired)
    pd.DataFrame(rows).to_csv(DEST / "periods.csv", index=False)


if __name__ == "__main__":
    run()

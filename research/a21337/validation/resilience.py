"""Stress the original decision boundaries without optimizing any of them on review dates."""

from __future__ import annotations

from copy import copy

import argparse
import numpy as np
import pandas as pd

from . import (
    baseline as b,
    controls,
    evidence as ev,
    execution as ex,
    intraday,
    ladder,
    offers,
    opening,
    reconcile,
)
from .data import END, read, put, tape

ROOT = b.ROOT / "reserve"
SPLIT = 5000
SEED = 20261217


def prefund(signal, part=SPLIT):
    cfg = signal[2].copy()
    cfg[:, :, 9] = part
    return (signal[0], signal[1], cfg, *signal[3:])


def folder(start, end=END):
    return ROOT / (start + "_" + end)


def operate(a, signal, start, end, review=True):
    root = folder(start, end)
    root.mkdir(exist_ok=True, parents=True)
    df, rows = b.run(a, signal, start, end)
    q = ev.ledger(a, rows, dict(ask=b.SALE))
    q["branch"] = signal[3][rows[:, 0].astype(int)]
    q["choices"] = signal[4][rows[:, 0].astype(int)]
    q.to_csv(root / "orders.csv", index=False)
    df.to_csv(root / "daily.csv", index=False)
    r = ev.summarize_path(df)
    r["trades"] = ev.trading(q, df)
    assert r["trades"]["closed"] == r["total"]["n"]
    r["reconciled"] = reconcile.replay(
        a, signal[0], signal[1], signal[2], start, end, offer=b.SALE, mode=ex.RANGE
    )
    sold = q[q.exit.ne("")].copy()
    sold["multiple"] = sold.used * sold.gain / (sold.budget / (SPLIT / 10000))
    portfolio = np.prod(1.0 + sold.multiple)
    if not r["total"]["end_held"]:
        assert np.isclose(portfolio, 1.0 + r["total"]["gain"])
    positive = sold.multiple.clip(lower=0).sort_values(ascending=False)
    r["removed"] = {
        str(n): float(portfolio / np.prod(1 + positive.iloc[:n]) - 1) for n in (1, 3, 5, 10, 15, 20)
    }
    r["max_trade"] = float(sold.multiple.max())
    r["min_trade"] = float(sold.multiple.min())
    r["risk_days"] = dict(
        count=int((df.dd > 1.0e-8).sum()),
        over_10=int((df.dd > 0.1).sum()),
        over_20=int((df.dd > 0.2).sum()),
    )
    r["by_branch"] = {
        str(k): dict(
            n=len(group),
            w=int((group.gain > 1.0e-11).sum()),
            gain=float(np.prod(1 + group.multiple) - 1),
        )
        for k, group in sold.groupby("branch")
    }
    put(root / "report.json", r)
    if review and end == END:
        manifest = read(opening.ROOT / "minutes.json")["hashes"]
        intraday.valuation(a, df, rows, dict(ask=b.SALE), root, manifest)
    return r


def pool(z, eligible, leader, *, loose=False):
    v = z.astype(np.float64, copy=False)
    r, r5, body, loc, vol, ma, prev = v[:, [0, 2, 5, 6, 9, 12, 19]].T
    strength, g1, g3, g5, g20, breadth = v[:, [25, 28, 29, 30, 32, 33]].T
    base = (
        eligible & (v[:, 8] > 2) & (r > -9.8) & (r < 9.8) & np.isfinite(v[:, [2, 4, 5, 9]]).all(axis=1)
    )
    amplitude = 1 if loose else 0
    pool = (
        base
        & (g1 > -0.25 * amplitude)
        & (breadth >= 0.5 - 0.05 * amplitude)
        & (loc > 0.65 - 0.05 * amplitude)
    )
    if leader:
        pool &= (
            (v[:, 7] >= 0.7 - 0.14 * amplitude)
            & (r > 3 - 0.5 * amplitude)
            & (prev < 12 + 2 * amplitude)
            & (strength >= 0.5 - 0.05 * amplitude)
            & (g3 > -0.5 * amplitude)
            & (body > 1 - 0.3 * amplitude)
            & (ma > -0.3 * amplitude)
        )
        val = 2 * loc + np.minimum(4, vol) + 0.35 * body + 2 * strength + breadth + 0.2 * g1
    else:
        pool &= (
            (v[:, 7] >= 2 - 0.4 * amplitude)
            & (v[:, 8] >= 3 - 0.2 * amplitude)
            & (prev < 10 + 2 * amplitude)
            & (r > 3.5 - 0.5 * amplitude)
            & (vol > 1.1 - 0.1 * amplitude)
            & (v[:, 15] > -0.3 * amplitude)
            & (ma > 1 - 0.3 * amplitude)
        )
        val = -r5 + 0.75 * r + loc + np.nan_to_num(g5) + 0.2 * np.nan_to_num(g20)
    ix = np.flatnonzero(pool & np.isfinite(val))
    return ix[np.argsort(-val[ix], kind="stable")]


def alternatives(a, s, m, n, seed=SEED):
    rng = np.random.default_rng(seed)
    p, g, c, leg, count = s
    following = np.full((4, a.n, 1), -1, np.int16)
    same = np.full((n, a.n, 1), -1, np.int16)
    matched = np.full_like(same, -1)
    for t in np.flatnonzero(p[0, :, 0] >= 0):
        ix = pool(a.features[t], a.eligible[t], leg[t] == 2903)
        assert ix[0] == p[0, t, 0] and len(ix) == count[t]
        following[: min(4, len(ix) - 1), t, 0] = ix[1:5]
        same[:, t, 0] = rng.choice(ix, size=n)
        # Matching is inside both the technical pattern and the chosen market regime.
        # Use prices, turnover amount and lagged volatility. Never match on subsequent execution.
        q = a.features[t, ix].astype(float)
        vol = np.nanstd(a.features[t - 19 : t + 1, ix, 0], axis=0)
        inputs = np.column_stack((np.log(q[:, 7]), np.log(q[:, 8]), np.log(a.cap[t, ix]), vol))
        ranks = pd.DataFrame(inputs).rank(pct=True).fillna(0.5).to_numpy()
        distances = np.sum((ranks - ranks[0]) ** 2, axis=1)
        near = ix[np.argsort(distances, kind="stable")[: min(15, len(ix))]]
        matched[:, t, 0] = rng.choice(near, size=n)
    return same, matched, following


def grid(a, p, g, c, start, end, mode=ex.RANGE):
    models = max(len(p), len(g), len(c))
    batch = 256
    out = []
    for i in range(0, models, batch):
        size = min(batch, models - i)
        picks = p[i : i + size] if len(p) > 1 else p
        gates = g[i : i + size] if len(g) > 1 else g
        rows = c[i : i + size].copy() if len(c) > 1 else np.repeat(c, size, axis=0)
        rows[:, :, 0] = np.arange(size)[:, None] if len(p) > 1 else 0
        rows[:, :, 1] = np.arange(size)[:, None] if len(g) > 1 else 0
        out.append(ladder.run(a, picks, gates, rows, start, end, mode))
    return np.vstack(out)


def jitter(a, s, m, n, seed=SEED):
    """Every probe is kept in the distribution. Never cherry-pick a neighbouring setting."""
    rng = np.random.default_rng(seed + 71)
    delta = rng.uniform(-1, 1, size=(n, 22))
    delta[0] = 0
    d = delta.T
    picks = np.full((n, a.n, 1), -1, np.int16)
    g = np.zeros((n, a.n), bool)
    c = np.broadcast_to(s[2], (n, a.n, 10)).copy()
    h = rng.integers(-1, 2, size=(n, 2))
    h[0] = 0
    for t in range(int(a.days.searchsorted(b.START)), a.n):
        row = m.iloc[t]
        lead = row.above20 >= 0.5 + 0.04 * d[0]
        gate = np.where(
            lead,
            (row.score >= 70 + np.rint(5 * d[1])) & (row["count"] >= 80 + np.rint(10 * d[2])),
            (row.market_vol > 1.10 + 0.04 * d[3]) & (row.advance > 0.5 + 0.035 * d[4]),
        )
        c[:, t, 3] = np.rint(10 * d[5]).astype(int)
        c[:, t, 4] = np.where(lead, 6 + h[:, 0], 4 + h[:, 1])
        c[:, t, 5] = np.where(lead, 0, 3 + np.rint(d[6]))
        g[:, t] = gate
        if not gate.any():
            continue
        z = a.features[t]
        for side in (False, True):
            active = np.flatnonzero(gate & (lead == side))
            if not len(active):
                continue
            ix = pool(z, a.eligible[t], side, loose=True)
            if not len(ix):
                continue
            v = z[ix].astype(float)
            r, r5, body, loc, amt, price, vol, ma, brk, prev = v[:, [0, 2, 5, 6, 7, 8, 9, 12, 15, 19]].T
            strength, g1, g3, g5, g20, breadth = v[:, [25, 28, 29, 30, 32, 33]].T
            y = d[:, active, None]
            ok = (g1 > y[7] * 0.25) & (breadth >= 0.5 + y[8] * 0.05) & (loc > 0.65 + y[9] * 0.05)
            if side:
                ok &= (
                    (amt >= 0.7 + 0.14 * y[10])
                    & (r > 3 + 0.5 * y[11])
                    & (prev < 12 + 2 * y[12])
                    & (strength >= 0.5 + 0.05 * y[13])
                    & (g3 > 0.5 * y[14])
                    & (body > 1 + 0.3 * y[15])
                    & (ma > 0.3 * y[16])
                )
                score = (
                    (2 + 0.2 * y[17]) * loc
                    + np.minimum(4, vol)
                    + (0.35 + 0.035 * y[18]) * body
                    + (2 + 0.2 * y[19]) * strength
                    + (1 + 0.1 * y[20]) * breadth
                    + (0.2 + 0.02 * y[21]) * g1
                )
            else:
                ok &= (
                    (amt >= 2 + 0.4 * y[10])
                    & (r > 3.5 + 0.5 * y[11])
                    & (prev < 10 + 2 * y[12])
                    & (price >= 3 + 0.2 * y[13])
                    & (vol > 1.1 + 0.1 * y[14])
                    & (brk > 0.3 * y[15])
                    & (ma > 1 + 0.3 * y[16])
                )
                score = (
                    -(1 + 0.1 * y[17]) * r5
                    + (0.75 + 0.075 * y[18]) * r
                    + (1 + 0.1 * y[19]) * loc
                    + (1 + 0.1 * y[20]) * np.nan_to_num(g5)
                    + (0.2 + 0.02 * y[21]) * np.nan_to_num(g20)
                )
            pos = np.argmax(np.where(ok, score, -np.inf), axis=1)
            picks[active, t, 0] = np.where(ok.any(axis=1), ix[pos], -1)
    # Verify the zero perturbation reproduces the unmodified selector down to tie order.
    assert np.array_equal(picks[0], s[0][0]) and np.array_equal(g[0], s[1][0])
    assert np.array_equal(c[0], s[2][0])
    return picks, g, c


def sensitivity(a, s, n=1000):
    m = b.history(a)
    p, g, c = s[:3]
    same, matched, next_rank = alternatives(a, s, m, n)
    print("controls ready", flush=True)
    varied = jitter(a, s, m, n + 1)
    print("neighbours ready", flush=True)
    rng = np.random.default_rng(SEED + 88)
    missing = rng.random((n, a.n))
    route = np.where(s[3] == 2903, 1, 2)
    for start, end in b.RANGES:
        root = folder(start, end)
        ref_stats = grid(a, p, g, c, start, end)[0]
        results = {}
        for name, rank, gate, conf in [
            ("same_pattern", same, g, c),
            ("nearby_risk", matched, g, c),
            ("threshold_jitter", *varied),
            ("miss_10", p, g & (missing >= 0.1), c),
            ("miss_25", p, g & (missing >= 0.25), c),
            ("skip_top_1", next_rank[0:1], g, c),
            ("skip_top_2", next_rank[1:2], g, c),
            ("lead_only", p, g & (route == 1), c),
            ("break_only", p, g & (route == 2), c),
            ("only_sh", p, g & np.char.endswith(a.codes[p[0, :, 0]], ".SH"), c),
            ("only_sz", p, g & np.char.endswith(a.codes[p[0, :, 0]], ".SZ"), c),
        ]:
            stats = grid(a, rank, gate, conf, start, end)
            if name == "threshold_jitter":
                assert np.allclose(ref_stats, stats[0])
                stats = stats[1:]
            results[name] = controls.dispersion(stats)
            results[name]["as_high"] = float(np.mean(stats[:, 5] >= ref_stats[5]))
        d = {}
        begin = a.days.searchsorted(start)
        for yr in range(int(start[:4]), int(end[:4]) + 1):
            df, _ = b.run(a, s, str(yr) + "0101", min(end, str(yr) + "1231"))
            d[str(yr)] = ev.summary(df)
        results["annual_fresh"] = d
        results["restart"] = controls.dispersion(
            np.stack([grid(a, p, g, c, day, end)[0] for day in a.days[begin : begin + 61]])
        )
        results["price"] = {}
        for mode, title in [
            (ex.RANGE, "ordinary"),
            (ex.RANGE_TICK, "tick"),
            (ex.RANGE_TOUCH, "touch"),
            (ex.ADVERSE, "worst"),
            (ex.RANGE_DEFER, "floor"),
            (ex.RANGE_DELAY, "later"),
            (ex.OPEN, "open_only"),
        ]:
            results["price"][title] = ev.summary(b.run(a, s, start, end, mode)[0])
        copied = copy(a)
        copied.auction = a.auction.copy()
        copied.auction[a.days < "20250116"] = False
        results["price"]["official_after_20250116"] = ev.summary(b.run(copied, s, start, end)[0])
        put(root / "stability.json", results)
        print(
            start,
            end,
            "gain",
            round(float(ref_stats[5] - 1), 3),
            {
                k: round(float(results[k]["positive"]), 3)
                for k in ("same_pattern", "nearby_risk", "threshold_jitter")
            },
            flush=True,
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--samples", type=int, default=1000)
    cli.add_argument("--audit", action="store_true")
    args = cli.parse_args()
    tape0 = offers.proxy(tape(END), earlier=True)
    settings = prefund(b.inputs(tape0))
    for start, end in b.RANGES:
        operate(tape0, settings, start, end)
    if not args.audit:
        sensitivity(tape0, settings, args.samples)

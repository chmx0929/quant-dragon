"""Stress opening-price attribution with fixed orders and full account replays.

Calibrate only the reliability of the public proxy on days when both series
exist. Never use this calibration for a selection signal or to amend a receipt.
One session can carry at most one executable order for this policy.
"""

from __future__ import annotations

import argparse
import numpy as np

from . import auction, baseline, execution as ex, ladder, order_sources
from .data import put

RATES = (0.005, 0.02, 0.05, 0.10, 0.25)


def overlap(a):
    approximate, single, confirmed, aligned = auction.checks(a)
    overlap = a.valid & (a.days >= auction.RECENT)[:, None]
    rows = {}
    for label, mask in [
        ("all", overlap),
        ("below_reference", overlap & (a.open < a.ref - 1)),
        ("below_reference_strict", overlap & (a.open < a.ref - 1) & single),
        ("floor", overlap & (a.open == a.floor)),
        ("upper", overlap & (a.open == a.ceil)),
    ]:
        proxy = mask & approximate
        days, stocks = np.nonzero(proxy)
        by_day = np.bincount(days, minlength=a.n)
        missing = np.bincount(days, weights=~confirmed[days, stocks], minlength=a.n)
        rows[label] = dict(
            observed=int(mask.sum()),
            supported=int(proxy.sum()),
            direct=int((mask & confirmed).sum()),
            unsupported=int((proxy & ~confirmed).sum()),
            max_session=float((missing / np.maximum(1, by_day)).max()),
            fraction=float((proxy & ~confirmed).sum() / max(1, proxy.sum())),
            refs_missing=int((mask & ~aligned).sum()),
        )
    return rows


def measure(a, s, start, end, samples):
    """Remove evidence on all securities of a day. A changed cost can alter later exits."""
    args = ex.period(a, start, end)
    lo, hi = args[-2:]
    last = min(hi, int(a.days.searchsorted(auction.RECENT)))
    data = ex.quotes(a)
    assert data.exact <= lo < last
    q = data._replace(auction=data.auction.copy())
    p, g, plans = s[:3]
    recipe = np.array(baseline.SALE, dtype=np.int32)
    rng = np.random.default_rng(20261217)

    def recalculate(ix):
        q.auction[ix] = False
        st, _, _ = ladder._path(q, p, g, plans[0], *args, ex.RANGE, False, recipe)
        q.auction[ix] = data.auction[ix]
        return np.asarray([st[0], st[1] / max(1, st[0]), st[5] - 1.0, st[6]])

    def report(row):
        return dict(n=int(row[0]), win=row[1], gain=row[2], dd=row[3])

    baseline_path, records = baseline.run(a, s, start, end)
    first = recalculate([])
    assert np.isclose(first[2] + 1, baseline_path.nav.iloc[-1]) and np.isclose(
        first[3], baseline_path.dd.max()
    )
    decision_days = sorted(
        {int(t) for r in records for t in (r[1], r[10]) if lo <= t < last}
    )
    lost = np.stack([recalculate([i]) for i in decision_days])
    ranking = np.argsort(lost[:, 2], kind="stable")
    risks = {
        "examples": len(decision_days),
        "samples": samples,
        "proxy": report(first),
        "direct_only": report(recalculate(np.arange(lo, last))),
        "random": {},
        "worst_single_days": {},
    }
    for n in (1, 3, 5, 10):
        select = [decision_days[i] for i in ranking[:n]]
        risks["worst_single_days"][n] = dict(
            dates=list(a.days[select]), **report(recalculate(select))
        )
    for rate in RATES:
        values = []
        for _ in range(samples):
            choice = lo + np.flatnonzero(rng.random(last - lo) < rate)
            values.append(recalculate(choice))
        stats = np.stack(values)
        risks["random"][str(rate)] = dict(
            median=report(np.median(stats, axis=0)),
            gain_p05=float(np.quantile(stats[:, 2], 0.05)),
            dd_p95=float(np.quantile(stats[:, 3], 0.95)),
            win_p05=float(np.quantile(stats[:, 1], 0.05)),
            loss=float(np.mean(stats[:, 2] < 0)),
        )
    return risks


def run(older=False, samples=2000):
    a, s, starts, end, root = order_sources.context(older)
    if not older:
        put(root / "overlap.json", overlap(a))
    for date in starts:
        if date >= auction.RECENT:
            continue
        stats = measure(a, s, date, end, samples)
        put(root / ("opening_risk_" + date + ".json"), stats)
        print(date, stats["random"]["0.05"]["median"], flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--older", action="store_true")
    cli.add_argument("--samples", type=int, default=2000)
    opt = cli.parse_args()
    run(opt.older, opt.samples)

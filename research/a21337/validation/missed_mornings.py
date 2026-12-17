"""Frozen two-sided publication-interruption stresses. See MISSED_MORNINGS.md."""

from __future__ import annotations

from unittest.mock import patch

import numpy as np
import pandas as pd

from config import a21337 as cfg
from online.a21337 import portfolio
from . import execution as ex, ladder
from .data import digest, put

SEED = 20261217
TRIALS = 4096


def interruption(length, width, count=None, start=None):
    """Enumerate a single outage, or draw exogenous outages in calendar blocks."""
    if not 1 <= width <= length:
        raise ValueError("invalid session block")
    days = np.arange(length)
    if count is None:
        for i in range(length - width + 1):
            yield days[i : i + width]
        return
    rng = np.random.default_rng([SEED, int(start), width])
    for _ in range(count):
        offset = rng.integers(width)
        index = (days + offset) // width
        flags = rng.random(index[-1] + 1) < 0.1
        yield np.flatnonzero(flags[index])


class Stress:
    """Compress only unused columns. Never change the date-specific closing signals."""

    def __init__(self, a, s, start, end):
        self.a, self.s = a, s
        self.start, self.end = start, end
        self.period = ex.period(a, start, end)
        _, _, lo, hi = self.period
        self.days = a.days[lo:hi]
        self.lo = lo
        p, g, c = s[:3]
        assert p.shape == (1, len(a.days), 1) and g.shape == p.shape[:2]
        assert c.shape == (1, len(a.days), 10)
        active = p[0, lo:hi, 0]
        self.names = columns = np.unique(active[active >= 0])
        positions = np.full(p.shape, -1, dtype=np.int16)
        positions[0, lo:hi, 0] = np.where(
            active >= 0, np.searchsorted(columns, active), -1
        )
        original = ex.quotes(a)
        self.original = ex.Quotes(
            *(np.ascontiguousarray(x[:, columns]) for x in original[:-1]),
            original.exact,
        )
        self.q = self.original._replace(
            allowed=self.original.allowed.copy(),
            sale=self.original.sale.copy(),
            valid=self.original.valid.copy(),
        )
        self.masks = [
            (getattr(self.q, key), getattr(self.original, key))
            for key in ("allowed", "sale", "valid")
        ]
        self.args = (
            positions,
            np.asarray(g, dtype=bool),
            np.asarray(c[0], dtype=np.int32),
            *self.period,
            ex.RANGE,
        )
        self.exit = np.asarray(cfg.OFFER, dtype=np.int32)
        self.checked = []

    def run(self, missing, save=False):
        # Block the independent purchase and sale flags, including the separate
        # floor-reopening fallback. The mark, close, price bands and gates remain.
        lost = missing + self.lo
        for flags, _ in self.masks:
            flags[lost] = False
        try:
            result = ladder._path(self.q, *self.args, save, self.exit)
        finally:
            for flags, initial in self.masks:
                flags[lost] = initial[lost]
        if not save:
            return result[0]
        stats, series, orders = result
        orders[:, 2] = self.names[orders[:, 2].astype(int)]
        return stats, series, orders

    def zero(self, folder):
        stats, rows, orders = self.run(np.array([], dtype=np.int64), True)
        old = pd.read_csv(folder / "daily.csv", dtype={"day": str})
        assert np.array_equal(old.day, self.days)
        # The public ledger reports daily counts, the execution kernel cumulative counts.
        old[["closed", "won", "entries"]] = old[["closed", "won", "entries"]].cumsum()
        np.testing.assert_array_equal(rows[:, 6], old.entries)
        np.testing.assert_array_equal(rows[:, 5] >= 0, old.raised)
        np.testing.assert_allclose(
            rows[:, [0, 1, 2, 3, 4, 7]],
            old[["nav", "cash", "hold", "closed", "won", "dd"]],
            atol=1e-10,
            rtol=1e-10,
        )
        full = ladder.run(
            self.a, *self.s[:3], self.start, self.end, ex.RANGE, True, cfg.OFFER
        )
        for x, y in zip(full, (stats, rows, orders), strict=True):
            np.testing.assert_array_equal(x, y)
        return stats

    def verify(self, missing, expected):
        """In a second account, drop receipts rather than changing execution flags."""
        from . import reconcile

        path = self.run(missing, True)
        np.testing.assert_array_equal(path[0], expected)
        unavailable = set(self.days[missing].tolist())
        original = portfolio.settle
        caught = {"buy": 0, "sell": 0}

        def omit(day, last, receipt, ticks):
            if day in unavailable:
                caught["buy"] += int(last["has_buy"])
                caught["sell"] += int(last["has_sell"])
                receipt = None
            return original(day, last, receipt, ticks)

        with (
            patch.object(ladder, "run", return_value=path),
            patch.object(portfolio, "settle", omit),
        ):
            proof = reconcile.replay(
                self.a,
                *self.s[:3],
                self.start,
                self.end,
                offer=cfg.OFFER,
                mode=ex.RANGE,
            )
        self.checked.append(dict(**proof, **caught))


def metrics(results):
    n = results[:, 0]
    w = results[:, 1]
    rate = np.divide(w, n, out=np.full(len(w), np.nan), where=n > 0)
    assert np.isfinite(results).all() and (results[:, 5] > 0).all()
    assert (n >= w).all() and (results[:, 4] >= n).all()
    return dict(
        rate=rate,
        gain=results[:, 5] - 1,
        dd=results[:, 6],
        count=n,
        won=w,
        held=results[:, 4] - n,
        cash=results[:, 13],
    )


def series(study, width, randomized, mode, base):
    n = len(study.days)
    args = (n, width, TRIALS if randomized else None, study.start)
    output = np.stack([study.run(missing) for missing in interruption(*args)])
    rows = metrics(output)
    assert np.isin(rows["held"], [0, 1]).all()
    low, peak = int(rows["gain"].argmin()), int(rows["dd"].argmax())
    verify = {0, low, peak} if randomized else {low, peak}
    for i, missing in enumerate(interruption(*args)):
        if i in verify:
            study.verify(missing, output[i])
    reference = metrics(base[None, :])
    result = dict(
        start=study.start,
        end=study.end,
        mode=mode,
        block=width,
        kind="draw" if randomized else "single",
        days=n,
        trials=len(output),
        open_rate=float(rows["held"].mean()),
        negative=float(np.mean(rows["gain"] < 0)),
        no_sales=int(np.sum(rows["count"] == 0)),
        lower=float(np.mean(rows["gain"] < reference["gain"][0] - 1e-11)),
        worst_date="" if randomized else str(study.days[low]),
        peak_date="" if randomized else str(study.days[peak]),
        max_dd=float(rows["dd"][peak]),
    )
    for key in ("gain", "dd", "rate", "count", "won"):
        v = rows[key]
        result[key + "_base"] = reference[key][0]
        result[key + "_worst_return"] = v[low]
        for pct in (5, 50, 95):
            result[f"{key}_p{pct:02}"] = float(np.nanpercentile(v, pct))
    return result


def run():
    from . import settled, verified_orders

    proof, results = [], []
    for early in (True, False):
        a, s, starts, end, root = settled.context(early)[:5]
        for mode in ("matched", "direct_only"):
            original = verified_orders.prices(a, mode == "direct_only")
            for start in starts:
                study = Stress(original, s, start, end)
                base = study.zero(root / mode / (start + "_" + end))
                nothing = study.run(np.arange(len(study.days)))
                assert (
                    nothing[5] == nothing[13] == 1
                    and nothing[0] == nothing[4] == nothing[6] == 0
                )
                for randomized in (False, True):
                    for width in (1, 5):
                        row = series(study, width, randomized, mode, base)
                        results.append(row)
                        print(
                            start,
                            mode,
                            row["kind"],
                            width,
                            round(row["gain_p50"], 4),
                            flush=True,
                        )
                proof.append(
                    dict(
                        mode=mode,
                        start=start,
                        end=end,
                        cases=len(study.checked),
                        rows=sum(x["days"] for x in study.checked),
                        buy=sum(x["buy"] for x in study.checked),
                        sell=sum(x["sell"] for x in study.checked),
                        worst=max(x["max_error"] for x in study.checked),
                    )
                )
    table = pd.DataFrame(results)
    assert len(table) == 48 and len(proof) == 12
    file = settled.ROOT / "missed_mornings.csv"
    table.to_csv(file, index=False, float_format="%.14g", lineterminator="\n")
    put(
        file.with_suffix(".json"),
        dict(
            sha=digest(file),
            windows=proof,
            total=int(table.trials.sum()),
            seed=SEED,
            samples=TRIALS,
        ),
    )


if __name__ == "__main__":
    run()

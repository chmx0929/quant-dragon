"""Raw quote to score audit. No cached rankings are used as inputs to the live path."""

from __future__ import annotations

import argparse
from functools import lru_cache
from time import perf_counter

import numpy as np
import pandas as pd

from engine.a21337_factors import COLUMNS, MARKET
from online.a21337 import model
from . import observations
from . import factors, learn
from .data import OUT, tape, DEV, digest, put, read


def raw_source(day):
    from research.p01.verify_online import PRICE, HASH
    from research.p01.business_grid.discovery.warmup import DIR

    assert digest(PRICE) == HASH
    with np.load(PRICE, allow_pickle=False) as z:
        hi = int(z["days"].searchsorted(day, "right"))
        q = {
            k: z[k][:hi].copy()
            for k in (
                "days",
                "open",
                "high",
                "low",
                "close",
                "pre_close",
                "amount",
                "pct_chg",
                "factor",
                "valid",
                "delisted",
                "ceiling",
                "floor",
                "halted",
            )
        }
        codes = z["codes"]
        listed = z["days"][z["listed"]]
    with np.load(DIR / "limits.npz", allow_pickle=False) as warm:
        assert digest(DIR / "limits.npz") == read(DIR / "manifest.json")["sha256"]
        n = len(warm["days"])
        assert np.array_equal(warm["days"], q["days"][:n]) and np.array_equal(
            warm["codes"], codes
        )
        q["ceiling"][:n] = warm["high"]
        q["floor"][:n] = warm["low"]
    days = q["days"]
    master = pd.DataFrame(
        dict(
            name=codes,
            list_date=listed,
            delist_date=np.where(
                q["delisted"].any(axis=0), days[q["delisted"].argmax(axis=0)], ""
            ),
        ),
        index=codes,
    )
    stub = pd.DataFrame({"limit": ["U"], "limit_times": [1]})

    @lru_cache(maxsize=96)
    def frame(i):
        keys = {
            k: q[k][i]
            for k in (
                "open",
                "high",
                "low",
                "close",
                "pre_close",
                "amount",
                "pct_chg",
                "halted",
            )
        }
        return pd.DataFrame(
            dict(
                **keys,
                day=days[i],
                adj_factor=q["factor"][i],
                st=~q["valid"][i],
                up_limit=q["ceiling"][i],
                down_limit=q["floor"][i],
            ),
            index=codes,
        )

    def inputs(day):
        k = int(days.searchsorted(day))
        assert days[k] == day
        return (
            dict(day=day, sessions=days[: k + 1].tolist()),
            {days[i]: frame(i) for i in range(k - 95, k + 1)},
            master,
            stub,
        )

    return inputs, codes


def audit(step=15, start="20220101", end=DEV, supplement=False, callback=None):
    from threadpoolctl import threadpool_limits
    from numba import set_num_threads

    set_num_threads(6)
    a = tape(end)
    fetch, codes = raw_source(a.days[-1])
    codepos = a.codes.searchsorted(codes)
    assert np.array_equal(a.codes[codepos], codes)
    x = factors.get(a)
    m = factors.daily(a)
    ok = learn.eligible(a)
    if supplement:
        from .precision import ROOT as cap_root

        @lru_cache(maxsize=61)
        def mv(i):
            return pd.Series(
                np.load(cap_root / (a.days[i] + ".npy"))[codepos], index=codes
            )
    else:

        @lru_cache(maxsize=61)
        def mv(i):
            return pd.Series(a.cap[i, codepos].astype(float) * 1e4, index=codes)

    delta = np.zeros(len(COLUMNS), np.int64)
    delta_m = np.zeros(len(MARKET))
    largest = np.zeros(len(COLUMNS))
    count = cases = bad_univ = 0
    clock = perf_counter()
    with threadpool_limits(limits=6, user_api="blas"):
        for t in range(int(a.days.searchsorted(start)), a.n, step):
            day = a.days[t]
            cal, raw, master, stub = fetch(day)
            panel = model.build(cal, raw, master, stub, diagnostics=True)
            assert np.array_equal(panel.valid, a.valid[t, codepos]), day
            hist = observations.history(
                raw, codes, {a.days[u]: mv(u) for u in range(t - 60, t + 1)}
            )
            z, market = observations.close_features(panel, hist)
            elig = observations.universe(panel, z, codes[~a.eligible[t, codepos]])
            bad_univ += int(np.sum(ok[t, codepos] != elig))
            b = x[t - 60, codepos][elig]
            new = z[elig]
            changes = ~np.isclose(new, b, rtol=1.0e-6, atol=1.0e-5, equal_nan=True)
            delta += changes.sum(axis=0)
            largest = np.maximum(
                largest, np.nan_to_num(abs(new - b), nan=0.0).max(axis=0)
            )
            delta_m = np.maximum(delta_m, abs(market - m[t]))
            if callback is not None:
                callback(a, t, panel, hist, z, market, elig, codepos)
            cases += int(elig.sum())
            count += 1
            if count == 1 or count % 75 == 0:
                print(
                    day,
                    count,
                    cases,
                    bad_univ,
                    delta.sum(),
                    round(perf_counter() - clock, 1),
                    flush=True,
                )
    out = dict(
        first=start,
        end=str(a.days[-1]),
        step=step,
        days=count,
        supplement=supplement,
        eligible=cases,
        universe_mismatches=bad_univ,
        feature_mismatches={k: int(n) for n, k in zip(delta, COLUMNS) if n},
        market_max={k: float(n) for n, k in zip(delta_m, MARKET) if n > 1.0e-8},
        max_diff={k: float(n) for n, k in zip(largest, COLUMNS) if n > 1.0e-5},
    )
    file = OUT / f"independent_{start}_{end}_{step}_{int(supplement)}.json"
    put(file, out)
    print(out, flush=True)
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--step", type=int, default=15)
    parser.add_argument("--start", default="20220101")
    parser.add_argument("--end", default=DEV)
    parser.add_argument("--supplement", action="store_true")
    opt = parser.parse_args()
    audit(opt.step, opt.start, opt.end, opt.supplement)

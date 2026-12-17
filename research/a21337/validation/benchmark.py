"""Predefined index comparisons only. Never used to reselect securities or tune strategy settings."""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd

from .data import ARTIFACTS, END, digest, put
from .dashboard import PERIODS, SOURCE
from .issuer_check import Loader

HOME = ARTIFACTS / "benchmark"
SERIES = ("H00300.CSI", "000300.SH", "000001.SH")


def load(code, query):
    file = HOME / (code + ".csv")
    if query is not None and not file.exists():
        f = query.fetch(
            "index_daily",
            "ts_code,trade_date,close,pre_close",
            ts_code=code,
            start_date="20101224",
            end_date="20261216",
        )
        assert len(f) > 3800 and f.ts_code.eq(code).all()
        HOME.mkdir(parents=True, exist_ok=True)
        f.to_csv(file, index=False)
    frame = pd.read_csv(file, dtype={"trade_date": str}).sort_values("trade_date")
    assert frame.ts_code.eq(code).all() and frame.trade_date.is_unique
    assert np.array_equal(frame.close.to_numpy()[:-1], frame.pre_close.to_numpy()[1:])
    assert (frame[["pre_close", "close"]] > 0).all().all()
    return frame.set_index("trade_date"), digest(file)


def metrics(curve):
    full = np.r_[1.0, curve]
    return dict(
        total=float(full[-1] - 1.0),
        drawdown=float(np.max(1 - full / np.maximum.accumulate(full))),
    )


def compare(f, logs, weight, seed):
    """One initial investment and the remaining cash. No rebalancing, leverage or trading of the index."""
    raw = f.close.to_numpy() / f.pre_close.iloc[0]
    path = 1 + (raw - 1) * weight
    returns = np.diff(np.log(np.r_[1.0, path]))
    paired = logs - returns
    rng = np.random.default_rng(seed)
    n = len(paired)
    block = 60
    out = []
    for _ in range(20):
        starts = rng.integers(0, n, (200, (n + block - 1) // block))
        ix = (starts[..., None] + np.arange(block)) % n
        out.extend(paired[ix.reshape(len(starts), -1)[:, :n]].sum(axis=1))
    lo, hi = np.quantile(out, [0.05, 0.95])
    return dict(
        **metrics(path),
        terminal_relative=np.expm1(paired.sum()),
        log_p05=lo,
        log_p95=hi,
        block=block,
        repeats=len(out),
        corr=float(np.corrcoef(returns, logs)[0, 1]),
    )


def run(fetch=False):
    query = Loader(1.2) if fetch else None
    rows = []
    hashes = {}
    for code in SERIES:
        frame, sig = load(code, query)
        hashes[code] = sig
        for start in PERIODS:
            earlier = start == "20110101"
            root = SOURCE / "earlier" if earlier else SOURCE
            end = "20161230" if earlier else END
            for variant in ("matched", "direct_only"):
                source = root / variant / (start + "_" + end) / "daily.csv"
                daily = pd.read_csv(source, dtype={"day": str})
                sample = frame.loc[start:end]
                assert sample.index.tolist() == daily.day.tolist()
                for weight in [1.0, 0.5]:
                    stats = compare(
                        sample, daily.logret.to_numpy(), weight, 20261217 + int(start)
                    )
                    rows.append(
                        dict(
                            benchmark=code,
                            initial_share=weight,
                            window=start,
                            through=end,
                            begin=daily.day.iloc[0],
                            variant=variant,
                            days=len(daily),
                            **stats,
                        )
                    )
                    if code == SERIES[0] and variant == "matched":
                        print(
                            start,
                            weight,
                            round(stats["total"], 4),
                            round(stats["drawdown"], 4),
                            round(stats["log_p05"], 4),
                            round(stats["log_p95"], 4),
                        )
    dest = SOURCE / "benchmark.csv"
    pd.DataFrame(rows).to_csv(dest, index=False)
    put(SOURCE / "benchmark.json", dict(series=hashes, sha=digest(dest)))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    run(p.parse_args().fetch)

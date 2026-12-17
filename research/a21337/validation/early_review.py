"""Compare the fixed policy in distant years, with dated risk records and real minute checks.

The 2011–16 era has no direct call auction prints. Keep its separate, adverse
valuation and avoid carrying a fictitious account across the data boundary.
"""

from __future__ import annotations

import argparse
from unittest.mock import patch

import numpy as np

from . import (
    baseline as b,
    decision_path,
    evidence as ev,
    execution as ex,
    fill_audit,
    intraday,
    minutes,
    order_sources,
    resilience,
    verified_orders,
)
from .data import OUT, digest, put, read


def run(fetch=False, delay=1.05, check=False):
    from config import a21337 as cfg

    a, s, (start,), end, root = order_sources.context(True)
    assert cfg.SEEDS["prior"] == digest(OUT / "old_cases/prior.json")
    earlier = read(OUT / "historical_path.json")
    study = dict(
        start=start,
        end=end,
        original=earlier["total"],
        risk=cfg.SEEDS["prior"],
        fingerprint=cfg.FINGERPRINT,
    )
    desired = {}
    tests = {"with_proxy": a, "direct_only": verified_orders.prices(a, True)}
    for label, quotes in tests.items():
        df, records = b.run(quotes, s, start, end)
        for code, dates in minutes.needed(quotes, records).items():
            desired.setdefault(code, set()).update(dates)
        with patch.object(resilience, "ROOT", root / label):
            folder = resilience.folder(start, end)
            info = resilience.operate(quotes, s, start, end, review=False)
            assert info["total"] == ev.summary(df)
            receipt = decision_path.review(quotes, s, quotes.market, start, end)
            put(folder / "production.json", receipt)
            more = {
                k: ev.summary(b.run(quotes, s, start, end, mode)[0])
                for k, mode in (
                    ("delay", ex.RANGE_DELAY),
                    ("no_reopen", ex.RANGE_DEFER),
                    ("one_tick", ex.RANGE_TICK),
                    ("touch", ex.RANGE_TOUCH),
                )
            }
            study[label] = dict(total=info["total"], annual=info["annual"], stress=more)
            print(label, info["total"], flush=True)
    put(root / "study.json", study)
    if fetch:
        minutes.gather(a, desired, root, delay)
    if fetch or check:
        manifest = read(root / "minutes.json")
        assert manifest["required"] == sum(len(v) for v in desired.values())
        assert manifest["cached"] + len(manifest["failed"]) == manifest["required"]
        for label, quotes in tests.items():
            folder = root / label / (start + "_" + end)
            df, records = b.run(quotes, s, start, end)
            intraday.valuation(
                quotes, df, records, dict(ask=b.SALE), folder, manifest["hashes"]
            )
            if manifest["cached"] and np.any(records[:, 7] > 0):
                with patch.object(fill_audit, "HOME", root / label / "raw_minutes"):
                    fill_audit.check(folder, manifest["hashes"], start)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", action="store_true")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--gap", type=float, default=1.05)
    args = parser.parse_args()
    run(args.fetch, args.gap, args.minutes)

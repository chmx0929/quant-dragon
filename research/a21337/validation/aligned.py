"""Rebuild all early input rows with dated ticker changes.

Only an internal key may be shared across code changes. The order itself must
use the exchange identifier in effect on that day, never a future ticker.
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch
from pathlib import Path
import argparse
import numpy as np
import pandas as pd

from . import distant_panel as dp, distant_risk as dr, identity, market_identity as mi
from .data import read, digest, put

ROOT = identity.ROOT
EARLY = ROOT / "earlier"


@contextmanager
def canonical():
    verified = dr.verified
    first = dp.universe

    def day_frame(path):
        df = verified(path)
        kind = path.parent.name
        if kind in {"daily", "daily_basic", "adj_factor", "stk_limit", "stk_auction_o"}:
            return mi.normalize(df, path.stem, kind == "daily")
        if kind in {"stock_st", "suspend_d", "share_float", "anns_d"}:
            df = df.assign(ts_code=df.ts_code.replace(mi.MAP))
            if kind == "stock_st":
                df = df.drop_duplicates(["trade_date", "ts_code"])
        return df

    def unique(days):
        origin = first(days)
        # The two retired symbols have no historical independent factor series.
        final = origin.loc[~origin.index.isin(mi.MAP)].copy()
        assert set(origin.index) - set(final.index) == {"000022.SZ", "000043.SZ"}
        final.to_csv(EARLY / "universe.csv", index_label="code")
        return final

    with (
        patch.object(dp, "HOME", EARLY),
        patch.object(dr, "HOME", EARLY),
        patch.object(dr, "verified", day_frame),
        patch.object(dp, "universe", unique),
    ):
        yield


def check():
    contract = read(ROOT / "policy.json")
    assert contract["sha"] == digest(Path(__file__).with_name("IDENTITY.md"))
    assert contract["original"] == digest(ROOT / "duplicates.json")
    return contract


def earlier():
    check()
    with patch.object(dp, "HOME", EARLY):
        return dp.historical()


def assemble():
    check()
    with canonical():
        dp.prepare()
    raw = dp.historical()
    corrected = earlier()
    assert np.array_equal(raw.days, corrected.days)
    loc = raw.codes.searchsorted(corrected.codes)
    assert np.array_equal(raw.codes[loc], corrected.codes)
    delta = raw.valid[:, loc] != corrected.valid
    idx = np.nonzero(delta)
    report = dict(
        before=len(raw.codes),
        after=len(corrected.codes),
        valid_differences=int(delta.sum()),
        old_valid={
            k: int(raw.valid[:, raw.codes.searchsorted(k)].sum())
            for k in ("000022.SZ", "000043.SZ")
        },
        changes=pd.Series(corrected.codes[idx[1]]).value_counts().to_dict(),
        score=int((corrected.market.score != raw.market.score).sum()),
        count=int((corrected.market["count"] != raw.market["count"]).sum()),
    )
    put(ROOT / "align_early.json", report)
    print(report, flush=True)
    assert not any(report["old_valid"].values())


if __name__ == "__main__":
    argparse.ArgumentParser().parse_args()
    assemble()

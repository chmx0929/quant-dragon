"""Measure read-only source coverage at the original handoff boundary in a disposable cache.

No formal run, approval, account, candidate selection, broker or publication.
An off-hours probe cannot establish the next session's exact publication time.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import pandas as pd

from config import a21337 as cfg
from online.a21337 import preopen, provider as src, risk
from .data import OUT, put, read


class ReadOnly:
    def __init__(self):
        self.__provider = src.client()
        self.calls = Counter()

    def __getattr__(self, key):
        if key not in {
            "anns_d",
            "share_float",
            "trade_cal",
            "stock_basic",
            "stock_st",
            "suspend_d",
            "stk_limit",
        }:
            raise AssertionError("no market prices or other requests permitted")

        def read(**kwargs):
            self.calls[key] += 1
            return getattr(self.__provider, key)(**kwargs)

        return read


def run():
    pro = ReadOnly()
    day = cfg.EFFECTIVE
    now = datetime.now(src.SH)
    assert day == "20261217" and now.strftime("%Y%m%d") == day and now.hour < 8
    cal = src.calendar(pro, day)
    assert cal["previous"] == cfg.PREVIOUS_DAY and cal["next"] == "20261218"
    state = dict(
        checked_at=now.isoformat(),
        profile=cfg.RULE_PROFILE,
        previous=cal["previous"],
        day=day,
        next=cal["next"],
        purpose="coverage_only",
        raw_execution=False,
    )
    # Yesterday's published status and boundaries can be tested for consistent schema and coverage.
    t = monotonic()
    previous = cfg.PREVIOUS_DAY
    st = preopen.refreshed(pro, previous, "stock_st", "ts_code,trade_date")
    limits = preopen.refreshed(
        pro, previous, "stk_limit", "ts_code,trade_date,pre_close,up_limit,down_limit"
    )
    halts = src.one_day(pro, previous, "suspend_d", optional=True)
    master = src.master(pro, day)
    old = pd.read_parquet(src.CACHE / "quotes" / (previous + ".parquet"))
    valid = old[old.open.notna() & old.index.isin(master.index)]
    both = valid.join(limits, rsuffix="_new")
    changed = (both.pre_close - both.pre_close_new).abs() > 0.005
    assert set(st.index) == set(old.index[old.st])
    state.update(
        previous_st=len(st),
        previous_halts=len(halts),
        previous_limits=len(limits),
        previous_valid_main=len(valid),
        active_master=len(master),
        ref_diff=int(changed.sum()),
        ref_missing=int(both.pre_close_new.isna().sum()),
        quote_seconds=monotonic() - t,
    )
    t = monotonic()
    with TemporaryDirectory(prefix="coverage_") as d:
        feed = risk.load_risk(pro, cal, "morning", Path(d))
        checks = risk.screen(feed)
        # Known dates outside the first 10,000 rows, plus an issuer without such a row.
        codes = sorted(
            {x[0] for x in read(OUT / "float_recheck.json")["survived"]} | {"000001.SZ"}
        )
        t1 = monotonic()
        samples = {}
        for code in codes:
            detail = risk.issuer_check(pro, code, day)
            combined = risk.merge_issuer(feed, detail)
            confirmed = risk.screen(combined)
            samples[code] = dict(
                disclosures=detail["announcements"],
                cased=len(detail["news"]),
                unlocks=len(detail["unlocks"]),
                added=len(combined["unlocks"]) - len(set(map(tuple, feed["unlocks"]))),
                risk=confirmed["blocked"].get(code, []),
            )
            if code != "000001.SZ":
                assert detail["unlocks"] and "临近解禁" in samples[code]["risk"]
        state.update(checked_issuers=samples, issuer_seconds=monotonic() - t1)
        state.update(
            disclosures=len(feed["news"]),
            unlocks=len(feed["unlocks"]),
            pending=len(checks["pending"]),
            blocked_main=int(master.index.isin(checks["blocked"]).sum()),
            risk_seconds=t1 - t,
        )
    assert not Path(d).exists()
    state.update(calls=dict(pro.calls), temporary_removed=True)
    put(OUT / "boundary_probe.json", state)
    print(state, flush=True)


if __name__ == "__main__":
    run()

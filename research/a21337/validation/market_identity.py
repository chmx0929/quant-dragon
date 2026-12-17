"""Correct alias double counts in the national breadth measure without changing selection."""

from __future__ import annotations
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from research.p01.business_grid.discovery import (
    breadth as history,
    external_prices as later,
)
from . import distant_risk as dr, identity as ident
from .data import digest, put, read

ROOT = ident.ROOT
CHANGES = (
    *ident.CHANGES,
    ("300114.SZ", "302132.SZ", "20250217", "2025-02-15/1222544408"),
)
MAP = {x: y for x, y, _, _ in CHANGES}
ALL = set(MAP) | set(MAP.values())
FIELDS = ["open", "high", "low", "close", "pre_close", "amount"]


def normalize(data, day, verify=False):
    """Stable series key with contemporary trading code preferred. Never infer a merger from a price match."""
    if not data.ts_code.isin(ALL).any():
        return data
    snapshot = data
    idx = set(data.ts_code)
    for old, current, d, _ in CHANGES:
        if old in idx and current in idx:
            subset = data.loc[data.ts_code.isin([old, current])]
            if verify:
                assert len(subset) == 2 and np.allclose(
                    subset[FIELDS].iloc[0], subset[FIELDS].iloc[1], rtol=0, atol=1.0e-5
                ), (day, old, current)
            snapshot = snapshot.loc[snapshot.ts_code.ne(current if day < d else old)]
    return snapshot.assign(ts_code=snapshot.ts_code.replace(MAP))


def process(day):
    raw = (
        ident.frame("daily", day)
        if day < "20220101"
        else dr.verified(later.reviewed.DEST / "spot/daily" / (day + ".parquet"))
    )
    assert raw.trade_date.eq(day).all() and raw.ts_code.is_unique
    pairs = []
    if day >= "20220101":
        equal = raw[raw.duplicated(FIELDS, keep=False) & raw.amount.gt(0)]
        if len(equal):
            pairs = [tuple(sorted(r.ts_code)) for _, r in equal.groupby(FIELDS)]
    adjusted = normalize(raw, day, True)
    row = dict(
        day=day,
        up=int((adjusted.pct_chg > 0).sum()),
        down=int((adjusted.pct_chg < 0).sum()),
        previous_up=int((raw.pct_chg > 0).sum()),
        previous_down=int((raw.pct_chg < 0).sum()),
        removed=len(raw) - len(adjusted),
    )
    if day < "20200101":
        price = normalize(ident.frame("stk_limit", day), day)
        q = adjusted.join(price.set_index("ts_code").up_limit, on="ts_code")
        q = q[q.up_limit.gt(0)]
        locks = set(q[q.close == q.up_limit].ts_code)
        failures = set(q[(q.high == q.up_limit) & (q.close < q.up_limit)].ts_code)
    else:
        locks = failures = set()
    return row, locks, failures, pairs


def official():
    prior = pd.read_parquet(history.DIR / "events.parquet")
    parts = [
        prior.loc[prior.trade_date.ge("20200101") & prior.trade_date.lt("20220101")]
    ]
    for page in sorted((later.DIR / "limits").rglob("*.parquet")):
        stamp = read(page.with_suffix(".json"))
        assert stamp["sha"] == digest(page)
        parts.append(pd.read_parquet(page))
    all_rows = pd.concat(parts, ignore_index=True)
    q = all_rows.loc[all_rows.limit.isin(["U", "Z"])].copy()
    assert not q.duplicated(["trade_date", "ts_code", "limit"]).any()
    q["ts_code"] = q.ts_code.replace(MAP)
    same = q.duplicated(["trade_date", "ts_code", "limit"], keep=False)
    if same.any():
        assert (
            q[same].groupby(["trade_date", "ts_code", "limit"]).limit_times.nunique()
            <= 1
        ).all()
    q = q.drop_duplicates(["trade_date", "ts_code", "limit"])
    return {d: v for d, v in q.groupby("trade_date")}, int(same.sum())


def run():
    audit = read(ROOT / "policy.json")
    assert audit["sha"] == digest(Path(__file__).with_name("IDENTITY.md"))
    assert audit["original"] == digest(ROOT / "duplicates.json")
    p = pd.read_csv(history.DIR / "daily.csv", dtype={"day": str})
    later0 = pd.read_csv(later.DIR / "state.csv", dtype={"day": str})
    after = pd.concat([p, later0], ignore_index=True).set_index("day").sort_index()
    assert after.index.is_unique
    official_by_date, dup = official()
    st = ident.prior_input.read_parts("stock_st")
    st = (
        st.assign(ts_code=st.ts_code.replace(MAP))
        .groupby("trade_date")
        .ts_code.agg(set)
        .to_dict()
    )
    days = list(sorted(set(ident.prior_input.calendar().trade_date) | set(after.index)))
    rows = []
    collisions = Counter()
    running = {}
    with ThreadPoolExecutor(5) as ex:
        for k, (r, upper, failed, repeats) in enumerate(ex.map(process, days)):
            day = r["day"]
            collisions.update(repeats)
            if day < "20200101":
                upper -= st[day]
                failed -= st[day]
                running = {c: running.get(c, 0) + 1 for c in upper}
                num, broken, height = (
                    len(upper),
                    len(failed),
                    max(running.values(), default=0),
                )
            else:
                q = official_by_date[day]
                u = q[q.limit.eq("U")]
                num, broken, height = (
                    len(u),
                    int(q.limit.eq("Z").sum()),
                    int(u.limit_times.fillna(1).max()) if len(u) else 0,
                )
            if day not in after.index:
                continue
            original = after.loc[day]
            assert (r["previous_up"], r["previous_down"]) == (
                original.up,
                original.down,
            ), day
            score = history.score_of(r["up"], r["down"], num, broken, height)[0]
            rows.append(
                dict(
                    **r,
                    count=num,
                    broken=broken,
                    board=height,
                    score=score,
                    original_score=int(original.score),
                    original_count=int(original["count"]),
                )
            )
            if k % 500 == 0:
                print(day, r["removed"], flush=True)
    out = pd.DataFrame(rows)
    assert out.day.tolist() == after.index.tolist()
    flag = (out.score >= 70) & (out["count"] >= 80)
    old = (out.original_score >= 70) & (out.original_count >= 80)
    out["gate_changed"] = flag != old
    target = ROOT / "market.csv"
    out.to_csv(target, index=False)
    summary = dict(
        days=len(out),
        removed=int(out.removed.sum()),
        collisions={"+".join(k): v for k, v in collisions.items() if v >= 2},
        limit_duplicates=dup,
        annual={},
        gate_days=list(out[out.gate_changed].day),
        sha=digest(target),
    )
    for year, group in out.groupby(out.day.str[:4]):
        summary["annual"][year] = dict(
            dates=len(group),
            removed=int(group.removed.sum()),
            score=int((group.score != group.original_score).sum()),
            count=int((group["count"] != group.original_count).sum()),
            gate=int(group.gate_changed.sum()),
        )
    put(ROOT / "national.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    run()

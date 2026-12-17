"""Reconstruct a historical main-board risk screen for independent stress only.

The archive has no contemporaneous manual sign-offs. Newly disclosed cases remain
blocked. Formal case closure titles alone cannot clear any issuer or shareholder.
"""

from __future__ import annotations

from collections import Counter

import numpy as np
import pandas as pd

from engine.v7_limits import halted_at
from online.a21337 import provider as src, risk
from research.p01.business_grid.discovery import vintage, pool, strict
from . import distant_source as raw
from .data import read, put, digest

ROOT = raw.FOLDER
HOME = ROOT / "stress"


def verified(path):
    label = read(path.with_suffix(".json"))
    assert (label.get("sha") or label.get("sha256")) == digest(path), path
    z = pd.read_parquet(path, use_threads=False)
    assert len(z) == label.get("rows", label.get("keep"))
    return z


def parts(name):
    files = sorted((ROOT / name).glob("*.parquet"))
    if name == "stock_st":
        files += [
            p
            for p in sorted((vintage.SRC / name).glob("*.parquet"))
            if p.stem <= raw.END
        ]
    assert files
    return pd.concat([verified(p) for p in files], ignore_index=True)


def population(days, master):
    st = parts("stock_st")
    assert set(days) <= set(st.trade_date)
    assert not st.duplicated(["trade_date", "ts_code"]).any()
    by_day = st.groupby("trade_date").ts_code.agg(set).to_dict()
    susp = parts("suspend_d")
    idx = {k: n for n, k in enumerate(master.index)}
    positions = {k: n for n, k in enumerate(days)}
    halted = np.zeros((len(days), len(master)), bool)
    special = np.zeros_like(halted)
    for d in days:
        special[positions[d], [idx[c] for c in by_day[d] if c in idx]] = True
    assert set(susp.suspend_type) == {"S"}
    temp = susp[susp.ts_code.isin(idx) & susp.trade_date.isin(positions)]
    timing = temp.suspend_timing.fillna("").map(lambda v: halted_at([v], "09:30"))
    snap = temp[timing]
    halted[snap.trade_date.map(positions), snap.ts_code.map(idx)] = True
    return by_day, special, halted


def notices():
    previous = read(ROOT / "source_news.json")
    assert previous["completed"] == previous["required"]
    rows = []
    coverage = []
    for name, meta in previous["files"].items():
        path = ROOT / name
        assert digest(path) == meta["sha"]
        item = read(path)
        assert item["day"] == path.stem and item["rows"] >= len(item["events"])
        coverage.append((item["day"], item["rows"]))
        rows.extend(item["events"])
    for path in sorted((vintage.SRC / "anns_d").glob("*.parquet")):
        if path.stem > raw.END:
            continue
        z = verified(path)
        coverage.append((path.stem, read(path.with_suffix(".json"))["raw"]))
        records = z[z.ts_code.str.fullmatch(risk.MAIN)][
            ["ts_code", "ann_date", "title", "rec_time"]
        ]
        rows.extend(records.fillna("").values.tolist())
    first = pd.DataFrame(coverage, columns=["date", "rows"]).sort_values("date")
    assert (
        first.date.tolist()
        == pd.date_range("20080101", raw.END).strftime("%Y%m%d").tolist()
    )
    n = pd.DataFrame(rows, columns=["code", "date", "title", "time"]).drop_duplicates()
    assert n.date.between("20080101", raw.END).all()
    return n, first


def known(ann, stamp, phase):
    """No anticipation before both provider timestamp and publication date."""
    return pool.visible(ann, stamp) if phase == "close" else strict.morning(ann, stamp)


def masks(days, codes, *, news=None):
    day_after = "20170103"
    dates = np.r_[days, np.array([day_after])]
    col = {c: j for j, c in enumerate(codes)}
    cases = np.zeros((2, len(days), len(codes)), bool)
    release = np.zeros_like(cases)
    supplemental = np.zeros_like(cases)
    n, coverage = notices() if news is None else news
    events = []
    opened = Counter()
    for row in n.itertuples():
        if row.code not in col:
            continue
        kind = risk.categorise(row.title)
        if not kind and pool.case_kind(row.title, True) == 1:
            kind = "case"
        if kind not in ("case", "unlock"):
            continue
        c = col[row.code]
        known_on = [known(row.date, row.time, key) for key in ("close", "morning")]
        if kind == "case":
            opened[row.date[:4]] += 1
        for i, when in enumerate(known_on):
            assert when >= row.date
            start = int(dates.searchsorted(when))
            if kind == "case":
                cases[i, start:, c] = True
            else:
                # In addition to the structured calendar, block pending unlock headlines.
                stop = int(dates.searchsorted(src.add(when, 60), "right"))
                supplemental[i, start:stop, c] = True
        events.append([row.code, row.date, kind, *known_on])
    unlocks = parts("share_float")
    candidates = unlocks[
        unlocks.ts_code.isin(codes)
        & unlocks.ann_date.notna()
        & unlocks.float_date.between(raw.FIRST, "20170130")
        & unlocks.ann_date.le(raw.END)
    ]
    for row in candidates.drop_duplicates(
        ["ts_code", "ann_date", "float_date"]
    ).itertuples():
        j = col[row.ts_code]
        first = int(dates.searchsorted(src.add(row.float_date, -30)))
        last = int(dates.searchsorted(row.float_date, "right"))
        # Day-of publication marks may lack usable time. First visibility is the next trading day.
        next_day = int(dates.searchsorted(row.ann_date, "right"))
        release[0, max(next_day, first - 1) : max(0, last - 1), j] = True
        release[1, max(next_day, first) : last, j] = True
    assert not np.any(release[0, :-1] & ~release[1, 1:])
    coverage["session"] = coverage.date.isin(days)
    coverage["absent"] = coverage.session & coverage.rows.eq(0)
    coverage["year"] = coverage.date.str[:4]
    counts = (
        coverage.groupby("year")[["rows", "session", "absent"]]
        .sum()
        .to_dict(orient="index")
    )
    total = cases | release | supplemental
    report = dict(
        cases=int(cases[0].sum()),
        headlines=int(supplemental[0].sum()),
        release=int(release[0].sum()),
        cases_found=dict(opened),
        years=counts,
        events=len(events),
        total_close=int(total[0].sum()),
        total_morning=int(total[1].sum()),
        unlocks=len(candidates),
        dates_missing=coverage.loc[coverage.absent, "date"].tolist(),
    )
    HOME.mkdir(exist_ok=True, parents=True)
    pd.DataFrame(
        events, columns=["code", "date", "kind", "first_close", "first_morning"]
    ).to_csv(HOME / "event_dates.csv", index=False)
    coverage.to_csv(HOME / "coverage.csv", index=False)
    put(HOME / "risks.json", report)
    np.savez_compressed(
        HOME / "masks.npz",
        days=days,
        codes=codes,
        cases=cases,
        releases=release,
        supplemental=supplemental,
    )
    return total, report

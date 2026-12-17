"""Cross-check announced vesting dates without changing a prior stock decision.

The 60-day title veto applies to the sparse 2011–16 stress tape alone.
No announcement is backdated to a future observed float date.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from online.a21337 import provider as src, disclosure
from research.p01.business_grid.discovery import prior_input as pi
from . import notice_index as cn, identity, distant_risk as dr, sizing
from .data import OUT, digest, put, read

ROOT = OUT / "supplement"
POLICY = ROOT / "unlock_contract.json"
FILE = ROOT / "unlocks.csv"
AUDIT = ROOT / "unlocks.json"
EARLY = "20161231"


def contract():
    meta = read(POLICY)
    assert meta["document"] == digest(Path(__file__).with_name("UNLOCK_AUDIT.md"))
    assert meta["capital"] == digest(sizing.FILE)
    assert meta["other"] == digest(ROOT / "evidence_contract.json")
    return digest(POLICY)


def inventory():
    policy = contract()
    frame = cn.load("release")
    assert set(frame.venue) <= {"SZZB", "SZZX", "SHZB"}
    titles = frame[
        frame.kind.eq("unlock") | frame.title.map(disclosure.additional)
    ].copy()
    titles["code"] = titles.code.replace(identity.MAP)
    titles["known"] = titles.date.map(lambda x: src.add(x, 1))
    titles["stop"] = titles.known.map(lambda x: src.add(x, 60))
    assert (titles.date < titles.known).all()
    assert (titles.date.ge("20090101") & titles.date.le("20181231")).all()
    titles = titles[
        ["code", "date", "known", "stop", "title", "aid", "file"]
    ].drop_duplicates()
    titles.sort_values(["code", "date", "aid"]).to_csv(FILE, index=False)
    # Descriptive coverage only. Do not infer an earlier decision from these joins.
    calendar = pd.concat(
        [dr.parts("share_float"), pd.read_parquet(pi.DIR / "releases.parquet")],
        ignore_index=True,
    ).drop_duplicates(["ts_code", "ann_date", "float_date"])
    calendar["code"] = calendar.ts_code.replace(identity.MAP)
    raw = titles[["code", "aid", "known"]].merge(
        calendar.dropna(subset=["ann_date", "float_date"]), on="code", how="inner"
    )
    valid = raw.ann_date.lt(raw.known) & raw.float_date.ge(raw.known)
    horizon = {x: src.add(x, 60) for x in raw.known.unique()}
    soon = valid & raw.float_date.le(raw.known.map(horizon))
    found = set(raw.loc[soon, "aid"])
    early = titles[titles.date.le(EARLY)]
    summary = dict(
        contract=policy,
        source=digest(cn.HOME / "release.csv"),
        sha=digest(FILE),
        total=len(frame),
        titles=len(titles),
        extra=int((~titles.aid.isin(frame.loc[frame.kind.eq("unlock"), "aid"])).sum()),
        securities=titles.code.nunique(),
        early=len(early),
        linked=len(found),
        years=titles.groupby(titles.date.str[:4]).size().to_dict(),
    )
    print(summary, flush=True)
    put(AUDIT, summary)


def titles():
    review = read(AUDIT)
    assert review["contract"] == contract() and review["sha"] == digest(FILE)
    assert review["source"] == digest(cn.HOME / "release.csv")
    return pd.read_csv(FILE, dtype=str, keep_default_na=False)


def masks(a):
    out = np.zeros_like(a.valid)
    if a.days[0] > EARLY:
        return out
    assert a.days[-1] <= EARLY
    idx = {c: i for i, c in enumerate(a.codes)}
    df = titles()
    for row in df[df.date.le(EARLY)].itertuples():
        if row.code in idx:
            out[
                a.days.searchsorted(row.known) : a.days.searchsorted(row.stop, "right"),
                idx[row.code],
            ] = True
    return out


def audit(folder):
    """Check every proposed transaction, including never-filled orders."""
    data = titles()
    q = pd.read_csv(
        folder / "notices.csv", dtype={"code": str, "day": str}, keep_default_na=False
    )
    q["code"] = q.code.replace(identity.MAP)
    matched = q[["day", "code", "bought"]].merge(data, on="code", how="inner")
    found = matched.loc[matched.day.between(matched.known, matched.stop)].sort_values(
        ["day", "code", "date", "aid"]
    )
    found.to_csv(folder / "cn_unlock.csv", index=False)
    return dict(
        assigned=len(q),
        examined=int(q.day.le("20181231").sum()),
        hits=len(found),
        purchases=int(found.bought.sum()),
        sha=digest(folder / "cn_unlock.csv"),
    )


if __name__ == "__main__":
    inventory()

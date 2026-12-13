"""三个严格顺序的入口。先锁定开发名单，再冻结唯一规则，最后打开复核段。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .common import (
    OUT,
    PRIMARY,
    RULE,
    SELECT_END,
    TRAIN_END,
    digest,
    read,
    save,
    schema,
)
from .grid import cache, coarse, execute, init, refine
from .selection import finalists, freeze, shortlist


def development(threads):
    p, bars = init(TRAIN_END, threads)
    for src in PRIMARY:
        execute(p, bars, src, ["train"], coarse, "grid", True)
    shortlist()
    books = pd.read_csv(OUT / "shortlist.csv")
    for src in PRIMARY:
        execute(p, bars, src, ["train"], lambda ev: refine(books, ev), "refine")
    finalists()


def check_stage():
    stage1, stage2 = read(OUT / "stage1.json"), read(OUT / "stage2.json")
    for r in (stage1, stage2):
        if any(r["schema"][k] != schema()[k] for k in ("price_hash", "protocol")):
            raise ValueError("试验协议或行情变化，须重跑开发")
    if stage1["shortlist_hash"] != digest(OUT / "shortlist.csv") or stage2[
        "finalists_hash"
    ] != digest(OUT / "finalists.parquet"):
        raise ValueError("入围名单变化")
    return pd.read_parquet(OUT / "finalists.parquet")


def verify_prefix(p, src, earlier, rebuild):
    rows, claims, index, meta = cache(p, src, rebuild)
    path = OUT / f"pool_{src}_{earlier}.npz"
    md = read(path.with_suffix(".json"))
    if digest(path) != md["sha256"]:
        raise ValueError("历史前缀输入已变化")
    with np.load(path) as z:
        n = len(z["index"])
        old = md["groups"]
        by_group = {tuple(x): i for i, x in enumerate(meta["groups"])}
        lookup = np.array([by_group[tuple(x)] for x in old])
        reverse = np.full(len(by_group), -1)
        reverse[lookup] = np.arange(len(lookup))
        np.testing.assert_allclose(
            z["index"], index[:n, lookup], rtol=0, atol=1e-12, equal_nan=True
        )
        use = np.flatnonzero(claims[:, 4] < n)
        cc = claims[use].copy()
        cc[:, 1] = reverse[cc[:, 1]]
        remap = np.full(len(claims), -1, np.int32)
        remap[use] = np.arange(len(use))
        rr = rows[rows[:, 0] < n].copy()
        rr[:, 7] = remap[rr[:, 7]]
        rr[:, 2] = reverse[rr[:, 2]]
        if (rr[:, 7] < 0).any():
            raise ValueError("截断前候选引用未来确认记录")
        np.testing.assert_array_equal(z["claims"], cc)
        np.testing.assert_array_equal(z["rows"], rr)
    return dict(
        source=src,
        cutoff=earlier,
        rows=len(rr),
        claims=len(cc),
        groups=len(old),
        days=n,
    )


def screening(threads):
    winners = check_stage()
    p, bars = init(SELECT_END, threads)
    checks = []
    for src in PRIMARY:
        checks.append(verify_prefix(p, src, TRAIN_END, True))
        execute(
            p,
            bars,
            src,
            ["select"],
            lambda ev: winners.loc[winners.event == ev, list(RULE)[1:]].to_numpy(
                dtype=np.int32
            ),
            "screen",
        )
    save(OUT / "dev_prefix.json", checks)
    freeze()


def locked():
    check_stage()
    lock = read(OUT / "frozen.json")
    for name, sha in lock["evidence"].items():
        if digest(OUT / name) != sha:
            raise ValueError("冻结规则的开发证据发生变化")
    return lock

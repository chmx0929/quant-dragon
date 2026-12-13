"""冻结后的全期描述统计。禁止把对照表作为对已失败复核的重新选参。"""

from __future__ import annotations

from time import perf_counter

import numpy as np
import pandas as pd

from . import account, features
from .common import END, OUT, PERIODS, PRIMARY, RULE, digest, period, read, save
from .grid import cache, coarse, frame, init, refine
from .pipeline import locked

# 每年空仓重启只是稳定性诊断，不能将各段报酬冒充全期不停机的账户。
HISTORY = {
    "long": PERIODS["long"],
    **{
        str(y): (max(str(y) + "0101", PERIODS["long"][0]), min(str(y) + "1231", END))
        for y in range(2022, 2027)
    },
    "short": PERIODS["short"],
}
SHORT_COLS = (
    "total",
    "dd",
    "closed",
    "wins",
    "open",
    "entry_days",
    "ex_best",
    "writeoffs",
)


def evidence():
    freeze = locked()
    post = read(OUT / "review.json")
    if post["frozen"] != digest(OUT / "frozen.json") or post["summary"] != digest(
        OUT / "summary.csv"
    ):
        raise ValueError("先完成唯一冻结规则的复核")
    return freeze


def census(threads):
    lock = evidence()
    p, z = init(END, threads)
    shortlist = pd.read_csv(OUT / "shortlist.csv")
    files = {}
    for source in PRIMARY:
        rows, _, index, _ = cache(p, source)
        market = z, account.segments(index)
        for ev in range(4):
            start = perf_counter()
            built = features.books(p, rows, index, ev)
            print(source, ev, "行情缓存", round(perf_counter() - start, 1), flush=True)
            for stage, prm in [("grid", coarse(ev)), ("refine", refine(shortlist, ev))]:
                if not len(prm):
                    continue
                # 二阶段含与第一阶段完全相同的组合，输出前精确去重。
                if stage == "refine":
                    original = (
                        (prm[:, 5:8] == 0).all(axis=1)
                        & np.isin(prm[:, 8], [1, 3, 10])
                        & (prm[:, 9] < 8)
                    )
                    prm = prm[~original]
                extra = {}
                for tag, pair in HISTORY.items():
                    res = account.run(
                        prm, p, period(p.days, *pair), market, index, built
                    )
                    if tag == "long":
                        all_results = frame(ev, prm, res)
                    else:
                        for key in SHORT_COLS:
                            col = res[:, account.FIELDS.index(key)]
                            extra[f"{tag}_{key}"] = (
                                col.astype(np.int32)
                                if key
                                in ("closed", "wins", "entry_days", "open", "writeoffs")
                                else col.copy()
                            )
                df = pd.concat([all_results, pd.DataFrame(extra)], axis=1)
                mask = (df[list(RULE)] == [lock["rule"][k] for k in RULE]).all(axis=1)
                if mask.any():
                    base = pd.read_csv(OUT / "summary.csv").query(
                        'source==@source and period=="long"'
                    )
                    np.testing.assert_allclose(
                        df.loc[mask, list(account.FIELDS)].values,
                        base[list(account.FIELDS)].values,
                        rtol=0,
                        atol=1e-7,
                    )
                path = OUT / f"history_{stage}_{source}_{ev}.parquet"
                df.to_parquet(path, compression="zstd", index=False)
                files[path.name] = dict(count=len(df), sha256=digest(path))
                print(path.name, len(df), round(perf_counter() - start, 1), flush=True)
                del df, all_results, extra
            del built
    save(
        OUT / "census.json",
        dict(files=files, frozen=digest(OUT / "frozen.json"), windows=HISTORY),
    )

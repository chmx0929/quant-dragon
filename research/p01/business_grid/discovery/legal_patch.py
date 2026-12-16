"""再核对 2018 年以后多页公告，防止供应商在同公司内改序导致漏项。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import pandas as pd
import numpy as np

from ..settings import require
from .common import table, dump, digest, init
from . import inputs, vintage, pool, semantic

DEST = semantic.DIR / "notices"


def again(day):
    path = DEST / "filtered" / (day + ".parquet")
    meta = path.with_suffix(".json")
    if meta.is_file() and path.is_file():
        saved = json.loads(meta.read_bytes())
        require(saved["hash"] == digest(path), "缓存指纹冲突 " + day)
        return saved
    z = vintage.notices(day, dict(ann_date=day))
    kept = inputs.clean("notice", z).drop_duplicates()
    table(path, kept)
    record = dict(day=day, raw=len(z), kept=len(kept), hash=digest(path))
    dump(meta, record)
    return record


def recalculate(original, revised):
    p, _ = pool.load_panel()
    store = []
    for flow in (original, revised):
        n = (
            flow.loc[flow.ts_code.isin(p.col)]
            .drop_duplicates(["ann_date", "ts_code", "title"])
            .copy()
        )
        n["eligible"] = [
            pool.visible(d, t) for d, t in zip(n.ann_date, n.rec_time, strict=True)
        ]
        updated, _ = pool.cases(p, n, True)
        usual, _ = pool.cases(p, n[n.title.str.contains(pool.roles_risk._KW)], False)
        n["eligible"] = n.ann_date
        direct, _ = pool.cases(p, n, True)
        store.append([updated, usual, direct])
    diff = {
        k: int(np.count_nonzero(x != y))
        for k, x, y in zip(["updated", "usual", "direct"], *store, strict=True)
    }
    dump(DEST / "masks.json", diff)
    print("case masks", diff, flush=True)
    require(sum(diff.values()) == 0, "补全后存在风险变化，需要重建候选")


def main():
    init()
    src = inputs.DIR
    meta = pd.read_csv(src / "notice_requests.csv", dtype={"first": str})
    days = meta.loc[meta.pages.gt(1), "first"].tolist()
    start = perf_counter()
    info = []
    with ThreadPoolExecutor(3) as executor:
        for i, record in enumerate(executor.map(again, days), 1):
            info.append(record)
            if i % 30 == 0:
                print(i, len(days), round(perf_counter() - start, 1), flush=True)
    counts = pd.DataFrame(info)
    counts["before"] = counts.day.map(meta.set_index("first").raw)
    table(DEST / "counts.csv", counts)
    z = pd.concat(
        [pd.read_parquet(DEST / "filtered" / (d + ".parquet")) for d in days],
        ignore_index=True,
    )
    prev = pd.read_parquet(src / "notice.parquet")
    join = ["ann_date", "ts_code", "title", "url"]
    target = prev[prev.ann_date.isin(days)]
    changed = z.merge(target, on=join, how="outer", indicator=True)
    changed = changed[changed._merge.ne("both")].copy()
    changed["case"] = changed.title.map(lambda t: str(pool.case_kind(t, True)))
    table(DEST / "changes.csv", changed)
    all_rows = pd.concat([prev, z], ignore_index=True).drop_duplicates(join)
    table(DEST / "union.parquet", all_rows)
    audit = dict(
        pages_rechecked=len(days),
        announcements=len(all_rows),
        missing=len(all_rows) - len(prev.drop_duplicates(join)),
        changed=len(changed),
        delta_raw=int(counts.raw.sum() - counts.before.sum()),
        source_sha=digest(src / "notice.parquet"),
        sha=digest(DEST / "union.parquet"),
    )
    dump(DEST / "audit.json", audit)
    print(audit, flush=True)
    recalculate(prev, all_rows)


if __name__ == "__main__":
    main()

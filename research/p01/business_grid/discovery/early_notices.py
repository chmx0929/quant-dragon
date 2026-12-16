"""补收早期退市、未进入 2022 年主板清单的发行人公告。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import pandas as pd
from . import event_feed as ff, issuer_titles as all_titles, prior_features
from .common import init, digest, dump, table
from ..settings import require

DIR = ff.DIR / "early_only"


def collect(code):
    path = DIR / "raw" / (code + ".parquet")
    meta = path.with_suffix(".json")
    if meta.exists():
        row = json.loads(meta.read_bytes())
        require(row["sha"] == digest(path) and row["code"] == code, "早期公告缓存变化")
        return row
    q = ff.span(code, ff.FIRST, prior_features.LAST)
    q = q.drop_duplicates(["ts_code", "ann_date", "title", "url"])
    table(path, q)
    info = dict(
        code=code, first=ff.FIRST, last=prior_features.LAST, n=len(q), sha=digest(path)
    )
    dump(meta, info)
    return info


def main():
    init()
    p = prior_features.load()[0]
    known = {k.stem for k in (all_titles.DIR / "raw").glob("*.parquet")}
    codes = sorted(set(p.codes) - known)
    require(len(known) == 3371 and len(codes) == 30, "早期发行人缺口变化")
    begin = perf_counter()
    sources = []
    with ThreadPoolExecutor(3) as pool:
        for r in pool.map(collect, codes):
            sources.append(r)
            print(r["code"], r["n"], round(perf_counter() - begin, 1), flush=True)
    table(DIR / "issuers.csv", pd.DataFrame(sources))
    q = pd.concat(
        [pd.read_parquet(DIR / "raw" / (k + ".parquet")) for k in codes],
        ignore_index=True,
    )
    table(DIR / "titles.parquet", q)
    extra = q[q.title.str.contains(ff.HIT, na=False)].copy()
    table(DIR / "risk.csv", extra)
    dump(
        DIR / "audit.json",
        dict(
            issuers=len(sources),
            announcements=len(q),
            risk=len(extra),
            files={
                name: digest(DIR / name)
                for name in ("risk.csv", "issuers.csv", "titles.parquet")
            },
        ),
    )
    print(len(q), len(extra), flush=True)


if __name__ == "__main__":
    main()

"""保留完整题名供离线规则独立验证，不因历史信号和后续解禁选取公司。"""

from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import pandas as pd
from . import event_feed as ff, issue_docs as iss
from .common import init, dump, digest, table
from ..settings import require
from ..peers import load_panel

DIR = iss.DIR / "complete_titles"
START = ff.FIRST
END = "20261204"


def one(code):
    file = DIR / "raw" / (code + ".parquet")
    meta = file.with_suffix(".json")
    earlier = ff.DIR / "announcements" / (code + ".parquet")
    if meta.is_file():
        info = json.loads(meta.read_bytes())
        require(
            info["first"] == START
            and info["last"] == END
            and info["sha"] == digest(file)
            and info["old"] == digest(earlier),
            "证券或时间范围变更",
        )
        return info
    raw = ff.span(code, START, END)
    cols = ["ts_code", "ann_date", "title", "url"]
    old = pd.read_parquet(earlier)
    old = old[old.ann_date <= END].drop_duplicates(cols)
    unique = raw.drop_duplicates(cols)
    diff = old[cols].merge(unique[cols], on=cols, how="outer", indicator=True)
    n = int(diff._merge.eq("left_only").sum())
    combined = pd.concat([unique, old], ignore_index=True).drop_duplicates(cols)
    table(file, combined)
    result = dict(
        code=code,
        first=START,
        last=END,
        n=len(raw),
        kept=len(combined),
        absent=n,
        old=digest(earlier),
        sha=digest(file),
    )
    dump(meta, result)
    return result


def capture(code):
    try:
        return one(code)
    except Exception as exc:
        return dict(code=code, error=type(exc).__name__)


def assemble():
    result = []
    src = pd.read_csv(DIR / "sources.csv")
    require("error" not in src and len(src) == 3371, "发行人记录不完整")
    for row in src.itertuples():
        file = DIR / "raw" / (row.code + ".parquet")
        require(digest(file) == row.sha, "公司题名库变化")
        titles = pd.read_parquet(file)
        text = titles.title.fillna("")
        mask = text.str.contains(
            r"锁定|限售|首发|发行|股份|流通|解禁|新股|上市报告|增资|立案|处罚|调查|固定收益|承诺|监管|半年|半年度报告|年年度报告|授予"
        )
        result.append(titles[mask].copy())
    combined = pd.concat(result, ignore_index=True)
    table(DIR / "broad.parquet", combined)
    dump(
        DIR / "audit.json",
        dict(
            issuers=len(src),
            total=int(src.kept.sum()),
            included=len(combined),
            reinstated=int(src.absent.sum()),
            files={x: digest(DIR / x) for x in ("sources.csv", "broad.parquet")},
        ),
    )
    print(
        len(src), int(src.kept.sum()), len(combined), int(src.absent.sum()), flush=True
    )


def main():
    init()
    panel, _ = load_panel()
    items = sorted(set(panel.codes))
    del panel
    require(len(items) == 3371, "发行人样本漂移")
    rows = []
    tick = perf_counter()
    with ThreadPoolExecutor(3) as pool:
        for n, result in enumerate(pool.map(capture, items), 1):
            rows.append(result)
            if n % 100 == 0 or n == 3 or "error" in result:
                print(
                    n,
                    len(items),
                    result.get("error", ""),
                    round(perf_counter() - tick, 1),
                    flush=True,
                )
    table(DIR / "sources.csv", pd.DataFrame(rows))
    assemble()


if __name__ == "__main__":
    main()

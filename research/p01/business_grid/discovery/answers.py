"""按发行人核对公开答复时间。提问和没有有效回复时间的记录不参与历史计算。"""

from concurrent.futures import ThreadPoolExecutor
import json
from time import perf_counter
import pandas as pd
from ..peers import load_panel
from ..settings import require
from . import event_feed as ef, inputs, vintage, strict
from .common import init, dump, table, digest

DIR = strict.ROOT / "company"
FIRST = "20200301"
LAST = "20261215"
FIELDS = ["ts_code", "trade_date", "pub_time", "q", "a"]


def source(code, start, end):
    vintage.throttle()
    tag = code[-2:].lower()
    require(tag in ("sz", "sh"), "非沪深证券")
    q = inputs.query(
        "irm_qa_" + tag,
        ts_code=code,
        start_date=start,
        end_date=end,
        fields=",".join(FIELDS),
        limit=3000,
    )
    if not len(q):
        return pd.DataFrame(columns=FIELDS), 1
    require(
        set(q) == set(FIELDS)
        and q.ts_code.eq(code).all()
        and q.trade_date.between(start, end).all(),
        "日期范围或证券错误",
    )
    if len(q) < 1900:
        return q, 1
    t = pd.date_range(start, end)
    mid = len(t) // 2
    require(mid > 0, "单日一股问答超过上限")
    a, count = source(code, start, t[mid - 1].strftime("%Y%m%d"))
    b, n = source(code, t[mid].strftime("%Y%m%d"), end)
    require(len(q) <= len(a) + len(b), "问答分段总数不符")
    return pd.concat([a, b], ignore_index=True), 1 + count + n


def visible(q):
    stamp = pd.to_datetime(q.pub_time, format="%Y-%m-%d %H:%M:%S", errors="coerce")
    answer = stamp.dt.strftime("%Y%m%d").fillna("")
    known = q.trade_date.where(q.trade_date >= answer, answer)
    valid = stamp.notna() & known.le(LAST) & q.a.fillna("").str.strip().ne("")
    src = q.loc[valid].copy()
    src["visible"] = known[valid]
    src = src.drop_duplicates(["ts_code", "q", "a", "visible"]).sort_values(
        ["visible", "pub_time", "trade_date"], kind="stable"
    )
    require(
        src.visible.ge(src.trade_date).all()
        and src.visible.ge(answer[valid].loc[src.index]).all(),
        "早于回复入库",
    )
    return src, dict(
        no_time=int(stamp.isna().sum()),
        late=int((answer > q.trade_date).sum()),
        prior=int((valid & (answer < q.trade_date)).sum()),
        removed=int(len(q) - len(src)),
    )


def one(code):
    path = DIR / "responses" / (code + ".parquet")
    meta = path.with_suffix(".json")
    if meta.is_file():
        obj = json.loads(meta.read_bytes())
        require(
            obj["first"] == FIRST
            and obj["last"] == LAST
            and obj["code"] == code
            and obj["sha"] == digest(path),
            "答复缓存失效",
        )
        return obj
    frame, calls = source(code, FIRST, LAST)
    q, stats = visible(frame)
    table(path, q)
    obj = dict(
        code=code,
        first=FIRST,
        last=LAST,
        calls=calls,
        total=len(frame),
        n=len(q),
        sha=digest(path),
        **stats,
    )
    dump(meta, obj)
    return obj


def guard(code):
    try:
        return one(code)
    except Exception as exc:
        return dict(code=code, error=type(exc).__name__)


def get(code):
    path = DIR / "responses" / (code + ".parquet")
    meta = json.loads(path.with_suffix(".json").read_bytes())
    require(meta["sha"] == digest(path), "答复文件变化")
    return pd.read_parquet(path)


def main():
    init()
    p, _ = load_panel()
    leaders = pd.read_parquet(strict.ROOT / "rolling/recent_trades.parquet")
    leads = leaders[
        leaders.algo.isin(("年度三买点", "固定双仓"))
        & leaders.entry.ne("")
        & ~leaders.verified
    ]
    codes = list(dict.fromkeys([*leads.code, *ef.traded().code, *p.codes]))
    require(set(codes) == set(p.codes), "需核验股票池范围")
    book = []
    start = perf_counter()
    with ThreadPoolExecutor(3) as pool:
        for i, row in enumerate(pool.map(guard, codes), 1):
            book.append(row)
            if i in (3, 55) or i % 100 == 0 or "error" in row:
                print(
                    i,
                    len(codes),
                    row["code"],
                    row.get("error", ""),
                    round(perf_counter() - start, 1),
                    flush=True,
                )
            if i == 15:
                require(sum("error" in item for item in book) < 10, "接口批量异常")
    x = pd.DataFrame(book)
    table(DIR / "index.csv", x)
    require("error" not in x, "仍有缺少回复快照")
    print(
        x[["total", "n", "calls", "no_time", "prior", "late", "removed"]]
        .sum()
        .to_dict(),
        flush=True,
    )


if __name__ == "__main__":
    main()

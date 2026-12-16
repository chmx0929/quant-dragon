"""按指数、交易日期批次提取可旁证的历史成分。只取原池同名指数，不添加新标签。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import json
import pandas as pd
from ..settings import require
from . import inputs, vintage, membership_source as ms
from .common import init, dump, digest, table

DIR = ms.DIR
CAP = {"dc": 8000, "tdx": 3000}
KEYS = ["trade_date", "ts_code", "con_code"]


def links(name):
    file = DIR / (name + "_index_links.parquet")
    z = pd.read_parquet(file)
    z = z[z.k.notna()].copy()
    z["k"] = z.k.astype(int)
    require(
        not z.duplicated(KEYS[:2]).any() and z.k.between(0, 322).all(),
        "外部指数或映射重复",
    )
    if name == "tdx":
        z["size"] = z.idx_count
    else:
        z["size"] = z.up_num + z.down_num
    return z.sort_values(["ts_code", "trade_date"])


def jobs(name, z):
    out = []
    for code, q in z.groupby("ts_code"):
        days = q.trade_date.to_list()
        membership = q["size"].fillna(40).clip(lower=5).to_numpy()
        a = 0
        while a < len(q):
            b = a
            threshold = 0.9 * CAP[name]
            high = membership[a]
            while b + 1 < len(q):
                high = max(high, membership[b + 1])
                delta = (pd.Timestamp(days[b + 1]) - pd.Timestamp(days[a])).days + 1
                if delta > 150 or delta * (high + 1) > threshold:
                    break
                b += 1
            out.append((name, code, days[a], days[b]))
            a = b + 1
    return out


def pull(name, code, start, end):
    cap = CAP[name]
    vintage.throttle()
    q = inputs.query(
        name + "_member",
        ts_code=code,
        start_date=start,
        end_date=end,
        fields=",".join(KEYS),
        limit=cap,
    )
    if len(q) == 0:
        return pd.DataFrame(columns=KEYS), 1
    require(
        q.ts_code.eq(code).all()
        and q.trade_date.between(start, end).all()
        and set(q) == set(KEYS),
        "成分返回越界",
    )
    if len(q) >= cap:
        dates = pd.date_range(start, end)
        require(len(dates) > 1, "单日单概念成分截断 " + code + start)
        half = len(dates) // 2
        a, n = pull(name, code, start, dates[half - 1].strftime("%Y%m%d"))
        b, m = pull(name, code, dates[half].strftime("%Y%m%d"), end)
        return pd.concat([a, b], ignore_index=True), 1 + n + m
    return q, 1


def part(task):
    name, code, start, end = task
    file = DIR / (name + "_member") / code / (start + "_" + end + ".parquet")
    note = file.with_suffix(".json")
    if note.exists():
        info = json.loads(note.read_bytes())
        require(
            list(task) == info["args"] and digest(file) == info["hash"], "成分分段变化"
        )
        return info
    frame, n = pull(*task)
    count = len(frame)
    # 已知目录跨类型重号的日期在组装时排除。成分计数仅记不同的股票代码。
    clean = frame[KEYS].drop_duplicates()
    require(clean.notna().all().all(), "成分代码缺失")
    table(file, clean)
    info = dict(
        args=list(task),
        file=str(file.relative_to(DIR)),
        raw=count,
        distinct=len(clean),
        requests=n,
        hash=digest(file),
    )
    dump(note, info)
    return info


def safe(task):
    try:
        return part(task)
    except Exception as ex:
        return dict(args=list(task), error=type(ex).__name__)


def merge(name, z, segments):
    groups = {}
    for src in segments:
        path = DIR / src["file"]
        require(digest(path) == src["hash"], "成员源文件指纹变化")
        code = src["args"][1]
        groups.setdefault(code, []).append(path)
    catalog = []
    count = []
    for code, g in z.groupby("ts_code"):
        q = pd.concat(
            [pd.read_parquet(file) for file in groups[code]], ignore_index=True
        )
        require(not q.duplicated(KEYS).any(), "供方成分分段重叠")
        joined = q.merge(g[KEYS[:2] + ["k"]], on=KEYS[:2], validate="many_to_one")
        actual = joined.groupby("trade_date").size().rename("observed")
        ref = g.merge(actual, left_on="trade_date", right_index=True, how="left")
        ref["observed"] = ref.observed.fillna(0).astype(int)
        ref["covered"] = ref.observed.gt(0) & ref.observed.ge(ref["size"])
        # 通达信有精确总数，数量不等即无法推断未列名；东财只能检查上涨和下跌的最少家数。
        if name == "tdx":
            ref["covered"] &= ref.observed.eq(ref["size"])
        ref["extra"] = ref.observed - ref["size"]
        count.append(ref)
        catalog.append(joined[["trade_date", "k", "con_code"]])
    members = pd.concat(catalog, ignore_index=True).drop_duplicates()
    coverage = pd.concat(count, ignore_index=True)
    store(name, members, coverage, segments)


def store(name, members, coverage, segments):
    dest = DIR / name
    table(dest / "coverage.parquet", coverage)
    table(dest / "members.parquet", members)
    table(dest / "missing.csv", coverage[~coverage.covered])
    stats = dict(
        matched=coverage.k.nunique(),
        days=coverage.trade_date.nunique(),
        dates=len(coverage),
        covered=int(coverage.covered.sum()),
        rows=len(members),
        pieces=len(segments),
        calls=sum(x["requests"] for x in segments),
        raw=sum(x["raw"] for x in segments),
        digest={k: digest(dest / k) for k in ["coverage.parquet", "members.parquet"]},
    )
    dump(dest / "stats.json", stats)
    print(name, stats, flush=True)


def kp():
    k = "kpl_concept_cons"
    z = ms.catalog(k)
    q = pd.read_parquet(DIR / (k + "_links.parquet"))
    q = q[q.k.notna()].copy()
    q["k"] = q.k.astype(int)
    require(not q.duplicated(KEYS[:2]).any(), "开盘啦同日同号存在多名")
    x = z.merge(q[KEYS[:2] + ["k"]], on=KEYS[:2], validate="many_to_one")
    count = (
        x.groupby(KEYS[:2], as_index=False).size().rename(columns={"size": "observed"})
    )
    coverage = q.merge(count, on=KEYS[:2], validate="one_to_one")
    require(len(coverage) == len(q), "题材分组缺失")
    coverage["covered"] = True
    rows = (
        x[["trade_date", "k", "con_code", "hot_num"]]
        .groupby(["trade_date", "k", "con_code"], as_index=False)
        .hot_num.max()
    )
    store("kpl", rows, coverage, [])


def run(name, limit):
    z = links(name)
    tasks = jobs(name, z)
    print("pieces", name, len(tasks), len(z), z.k.nunique(), flush=True)
    if limit:
        tasks = tasks[:limit]
    start = perf_counter()
    segments = []
    with ThreadPoolExecutor(4) as ex:
        for i, r in enumerate(ex.map(safe, tasks), 1):
            if i % 100 == 0 or i == len(tasks) or "error" in r:
                print(
                    name,
                    i,
                    len(tasks),
                    r.get("error", ""),
                    r["args"][1],
                    round(perf_counter() - start, 1),
                    flush=True,
                )
            segments.append(r)
    if limit:
        return
    dump(DIR / (name + "_manifest.json"), dict(segments=segments))
    if not any("error" in x for x in segments):
        merge(name, z, segments)


def main():
    c = argparse.ArgumentParser()
    c.add_argument(
        "--names", nargs="+", default=["dc", "tdx", "kpl"], choices=["dc", "tdx", "kpl"]
    )
    c.add_argument("--limit", type=int, default=0)
    opt = c.parse_args()
    init()
    for name in opt.names:
        if name == "kpl":
            kp()
        else:
            run(name, opt.limit)


if __name__ == "__main__":
    main()

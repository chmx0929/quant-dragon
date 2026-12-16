"""对交易信号复核公告原件。全文只在本地检索，不把模糊线索反向当作训练标注。"""

from types import SimpleNamespace
from time import sleep, perf_counter
import argparse
import json
import re
import gzip
import numpy as np
import pandas as pd
from .. import issuers, receipts, disclosures, relevance
from ..settings import OUT, require
from .common import ROOT, init, table, dump
from . import earnings

DIR = ROOT / "originals"
KEEP = ("dominant", "limited", "steady24", "walk", "steady25", "full")
BUSINESS = re.compile(
    "主营业务|主要业务|主要产品|核心产品|主要经营|业务板块|产品类别|产品线|收入构成|产品名称"
)
ACTOR = re.compile(
    "本公司|公司|本集团|我们|自主研发|主要从事|主营|本企业|主要产品|核心产品"
)
ACTION = re.compile("生产|制造|销售|供应|提供|承接|研发|运营|开发|业务|产品|经销|服务")
SKIP = re.compile(
    "拟投|未来|预测|争取|力争|计划|布局|筹建|参股|股东|投资者|基金|下游客户|证券代码|应收账款|非主营|尚未|未涉及|无关|概念股|合作意向|投资对象|关联方|预计"
)
SOURCES = ["rules", "learn", "lagged", "mix"]


def targets(kinds, modes, gross=False, names=KEEP):
    chunks = []
    base = ROOT / "gross" if gross else ROOT
    for kind in kinds:
        for mode in modes:
            folder = base / "sweeps/all" / kind / mode
            if not (folder / "acceptance.json").exists():
                continue
            orders = pd.read_parquet(folder / "orders.parquet")
            if gross and (folder / "fills.parquet").exists() and "annual" in names:
                extra = pd.read_csv(folder / "finalists.csv")
                keep = extra.loc[extra.annual.eq(1), "objective"]
                ann = pd.read_parquet(folder / "fills.parquet")
                ann = ann[ann.objective.isin(keep)].copy()
                ann["objective"] = "annual"
                orders = pd.concat([orders, ann], ignore_index=True)
            q = orders[
                orders.objective.isin(names) & orders.k.ge(0) & orders.entry.ne("")
            ].copy()
            q = q[
                [
                    "signal",
                    "code",
                    "k",
                    "concept",
                    "verified",
                    "clear",
                    "net",
                    "objective",
                ]
            ]
            q["kind"] = kind
            q["mode"] = mode
            q["priority"] = (
                q.objective.map({k: i for i, k in enumerate(names)}) * 100
                + modes.index(mode) * 3
                + kinds.index(kind)
            )
            chunks.append(q)
    all0 = pd.concat(chunks, ignore_index=True)
    all0["period"] = all0.signal.map(receipts.window)
    dates = []
    for period in sorted(all0.period.unique()):
        d = pd.read_parquet(earnings.source("disclosure", period))
        dates.append(
            d.dropna(subset=["actual_date"]).rename(
                columns={"ts_code": "code", "end_date": "period"}
            )
        )
    data = all0.merge(
        pd.concat(dates, ignore_index=True),
        on=["code", "period"],
        how="left",
        validate="many_to_one",
    )
    acc = pd.read_parquet(earnings.DIR / "receipts.parquet")
    data = data.merge(
        acc[
            [
                "code",
                "k",
                "period",
                "bz_item",
                "bz_sales",
                "ratio",
                "announced",
                "valid",
            ]
        ],
        on=["code", "period", "k"],
        how="left",
        validate="many_to_one",
    )
    data.loc[
        data.announced.fillna("99999999") >= data.signal,
        ["bz_item", "ratio", "bz_sales"],
    ] = np.nan
    return data.sort_values(["priority", "signal", "code"])


def words():
    terms = pd.read_csv(OUT / "financial_terms.csv", keep_default_na=False)
    generic = pd.read_csv(OUT / "business_terms.csv", keep_default_na=False)
    require(terms.concept.tolist() == generic.name.tolist(), "复核概念序号偏移")
    return {
        int(r.k): list(
            dict.fromkeys(
                t
                for t in (r.terms + "、" + generic.iloc[r.k]["keys"]).split("、")
                if len(t) > 1
            )
        )
        for r in terms.itertuples()
    }


def indicator(page, concept, keys):
    best = (0, "")
    for clause in re.split(r"[。；;]", page):
        if not clause:
            continue
        hit = relevance.evidence(clause, keys, profile=concept)
        if not hit:
            continue
        start = clause.lower().find(hit.lower())
        context = clause[max(0, start - 68) : start + len(hit) + 60]
        if start < 0 or SKIP.search(context):
            continue
        level = 1
        if ACTOR.search(context) and ACTION.search(context):
            level = 3 if BUSINESS.search(context) else 2
        if level > best[0]:
            best = (level, hit)
    return best


def extract(pages, record, keys):
    result = dict(level=0, hit="", page=0, amount_page=0)
    if (
        record.bz_item
        and isinstance(record.bz_item, str)
        and np.isfinite(record.bz_sales)
    ):
        distance, page, _ = issuers.matches(pages, record.bz_item, record.bz_sales)
        if pd.notna(page) and page > 0 and distance <= 100:
            result["amount_page"] = int(page)
    if not keys:
        return result
    test = re.compile("|".join(re.escape(k) for k in keys), re.I)
    for i, page in enumerate(pages):
        if not test.search(page):
            continue
        level, hit = indicator(page, record.concept, keys)
        if level > result["level"]:
            result.update(level=level, hit=hit, page=i + 1)
        if level == 3:
            break
    return result


def parse(data, digest):
    path = issuers.TEMP / (digest + ".pages.gz")
    if path.exists():
        return json.loads(gzip.decompress(path.read_bytes()))
    pages = issuers.parse(data)
    path.write_bytes(
        gzip.compress(json.dumps(pages, ensure_ascii=False).encode(), compresslevel=1)
    )
    return pages


def fetch_records(frame, terms, api):
    first = frame.iloc[0]
    item = SimpleNamespace(
        code=first.code, period=first.period, actual_date=first.actual_date
    )
    require(
        pd.notna(first.actual_date) and (frame.signal > first.actual_date).all(),
        "缺当时可见原件",
    )
    info, text = issuers.fetch(api, item)
    pages = parse(text, info["sha256"])
    out = []
    for record in frame.drop_duplicates(["k"]).itertuples():
        detail = extract(pages, record, terms[record.k])
        out.append(
            dict(
                code=record.code,
                period=record.period,
                k=int(record.k),
                date=info["day"],
                url=info["url"],
                hash=info["sha256"],
                pages=len(pages),
                **detail,
            )
        )
    return out


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--kinds", default=SOURCES, nargs="+")
    cli.add_argument(
        "--modes",
        default=["clear", "priority", "agree", "dynamic", "backed"],
        nargs="+",
    )
    cli.add_argument("--names", nargs="+", default=KEEP)
    cli.add_argument("--gross", action="store_true")
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--label", default="first")
    cli.add_argument("--offline", action="store_true")
    args = cli.parse_args()
    init()
    data = targets(args.kinds, args.modes, args.gross, args.names)
    data = data[data.objective.isin(args.names)]
    table(DIR / (args.label + "_signals.csv"), data)
    terms = words()
    api = None if args.offline else disclosures.client()
    groups = data.groupby(["code", "period"], sort=False)
    idx = []
    missing = []
    start = perf_counter()
    print("documents", len(groups), "orders", len(data), flush=True)
    for i, ((code, period), frame) in enumerate(groups):
        if args.limit and i >= args.limit:
            break
        path = DIR / "index_v2" / (code + "_" + period + ".json")
        seen = json.loads(path.read_bytes()) if path.exists() else []
        if not set(frame.k) <= set(x["k"] for x in seen):
            if not args.offline:
                try:
                    rows = fetch_records(
                        frame[~frame.k.isin([z["k"] for z in seen])], terms, api
                    )
                    seen.extend(rows)
                    dump(path, seen)
                except Exception as exc:
                    note = (
                        str(exc)[:50]
                        if isinstance(exc, ValueError)
                        else type(exc).__name__
                    )
                    missing.append(dict(code=code, period=period, issue=note))
                    print("unresolved", i, code, period, note, flush=True)
                sleep(0.45)
        idx.extend(seen)
        if (i + 1) % 25 == 0:
            print(
                i + 1,
                len(groups),
                len(idx),
                len(missing),
                round(perf_counter() - start, 1),
                flush=True,
            )
    table(
        DIR / (args.label + "_missing.csv"),
        pd.DataFrame(missing, columns=["code", "period", "issue"]),
    )
    require(len(idx) > 0, "未取得原件")
    report = data.merge(
        pd.DataFrame(idx),
        on=["code", "period", "k"],
        how="left",
        validate="many_to_one",
    )
    valid = report.date.fillna("99999999") < report.signal
    require((valid | report.date.isna()).all(), "报告非历史可见")
    report["evidence"] = np.select(
        [
            ~valid,
            report.amount_page.gt(0) & report.valid.eq(True),
            report.level.ge(2),
            report.level.eq(1),
        ],
        ["缺当时原件", "分项与金额同页", "经营语境线索", "仅检出相关词"],
        default="未见词典业务",
    )
    report["link"] = [
        url + ("#page=" + str(int(at)) if pd.notna(at) and at > 0 else "")
        if isinstance(url, str)
        else ""
        for url, at in zip(
            report.url,
            report.amount_page.where(report.amount_page.gt(0), report.page),
            strict=True,
        )
    ]
    table(DIR / (args.label + "_checked.csv"), report)
    count = (
        report.groupby(["kind", "mode", "objective", "evidence"])
        .size()
        .unstack(fill_value=0)
    )
    table(DIR / (args.label + "_coverage.csv"), count.reset_index())
    print(count.head(8).to_string(), flush=True)


if __name__ == "__main__":
    main()

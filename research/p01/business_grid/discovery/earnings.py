"""按当时已披露的业务分项独立识别，不以 2026 年的指数成员名单缩小匹配对象。"""

from time import perf_counter, sleep
from unittest.mock import patch
import re
import pandas as pd
import numpy as np
from .. import receipts, disclosures, financial_labels
from ..settings import OUT, require
from .common import init, digest, table, dump
from .vintage import DIR as HISTORY

DIR = HISTORY / "filings"
OLD = tuple(
    str(y) + d
    for y in range(2016, 2021)
    for d in ("0630", "1231")
    if y != 2020 or d == "0630"
)


def source(key, period):
    if period in OLD:
        return DIR / f"{period}_{key}.parquet"
    return disclosures.CACHE / f"{period}_{key}.parquet"


def inventory():
    api = None
    rows = []
    for period in OLD:
        for key in disclosures.REQUESTS:
            path = source(key, period)
            if not path.exists():
                if api is None:
                    api = disclosures.client()
                f = disclosures.fetch(api, key, period)
                table(path, f)
                sleep(0.5)
            else:
                f = pd.read_parquet(path)
            require(len(f) > 0 and f.end_date.eq(period).all(), "历史申报缺期")
            rows.append(
                dict(period=period, source=key, rows=len(f), sha256=digest(path))
            )
            print(period, key, len(f), flush=True)
    both = pd.concat(
        [
            pd.DataFrame(rows),
            pd.read_csv(disclosures.CACHE / "inventory.csv", dtype={"period": str}),
        ],
        ignore_index=True,
    )
    table(DIR / "inventory.csv", both)
    return both.set_index(["period", "source"])


def match(frame, terms):
    # 先用词典的第一个字符缩小搜索范围。证据判断仍由完整规则复核。
    labels = frame.bz_item.fillna("").drop_duplicates().to_list()
    lookup = {}
    for text in labels:
        value = str(text).strip()
        for ch in set(value.upper()):
            lookup.setdefault(ch, set()).add(value)
    result = []
    for row in terms.itertuples():
        keys = tuple(k for k in row.terms.split("、") if k)
        exact = tuple(k for k in row.exact.split("、") if k)
        words = keys + exact
        if not words:
            continue
        initial = {k[0].upper() for k in words}
        options = set().union(*(lookup.get(h, set()) for h in initial))
        expr = re.compile("|".join(re.escape(k) for k in words), re.I)
        for item in sorted(options):
            if not expr.search(item):
                continue
            hit = financial_labels.proof(row.concept, item, keys)
            if hit:
                result.append(dict(k=row.k, concept=row.concept, bz_item=item, hit=hit))
    mapping = pd.DataFrame(result)
    require(not mapping.duplicated(["k", "bz_item"]).any(), "业务分项匹配冲突")
    table(DIR / "mapping.parquet", mapping)
    return mapping


def build():
    start = perf_counter()
    init()
    book = inventory()
    with patch.object(disclosures, "file", source):
        frames = [
            receipts.period_data(period, book)
            for period in sorted(set(OLD + disclosures.PERIODS))
        ]
    data = pd.concat(frames, ignore_index=True)
    del frames
    data = data[data.code.str.match(r"^(?:[036]\d{5})\.(?:SH|SZ)$")].copy()
    terms = pd.read_csv(OUT / "financial_terms.csv", keep_default_na=False)
    require(terms.k.tolist() == list(range(323)), "概念池变动")
    mapping = match(data, terms)
    sales = data.merge(mapping, on="bz_item", how="inner")
    sales.sort_values(
        ["period", "k", "code", "bz_sales", "bz_code", "bz_item"],
        ascending=[True, True, True, False, False, True],
        kind="stable",
        inplace=True,
    )
    sales = sales.drop_duplicates(["period", "k", "code"]).reset_index(drop=True)
    sales["valid"] = ~(
        (sales.code == "603199.SH")
        & (sales.period == "20230630")
        & (sales.bz_item == "索道缆车业务")
    )
    sales["id"] = np.arange(1, len(sales) + 1)
    require(
        (sales.announced > sales.period).all() and sales.bz_sales.gt(0).all(),
        "分项时点错误",
    )
    old = pd.read_parquet(OUT / "financial_evidence.parquet")
    mask = old.code.str.match(r"^(?:[036]\d{5})\.(?:SH|SZ)$")
    check = old.loc[mask, ["period", "k", "code", "bz_item", "bz_sales"]].merge(
        sales,
        on=["period", "k", "code"],
        how="left",
        validate="one_to_one",
        suffixes=("_orig", ""),
    )
    misses = check[
        ~np.isclose(check.bz_sales_orig, check.bz_sales)
        | check.bz_item.ne(check.bz_item_orig)
    ]
    table(DIR / "differences.csv", misses)
    require(not len(misses), "原财报与去成分后对照不符")
    dest = DIR / "receipts.parquet"
    table(dest, sales)
    table(
        DIR / "coverage.csv",
        sales.groupby("period", as_index=False).agg(
            evidence=("code", "size"),
            stocks=("code", "nunique"),
            themes=("k", "nunique"),
            main=("ratio", lambda s: int((s >= 0.10).sum())),
        ),
    )
    stats = dict(
        periods=sales.period.nunique(),
        items=len(data),
        observed=len(sales),
        matching=len(check),
        companies=sales.code.nunique(),
        concepts=sales.k.nunique(),
        sha256=digest(dest),
        elapsed=perf_counter() - start,
    )
    dump(DIR / "summary.json", stats)
    print(stats, flush=True)


if __name__ == "__main__":
    build()

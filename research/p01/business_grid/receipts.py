"""按共同已披露的年报、半年报确认分项收入。业务归属与价格表现独立。"""

from hashlib import sha256

import numpy as np
import pandas as pd

from . import disclosures as reports, financial_labels as labels, themes
from .settings import OUT, require, check, csv, save


def window(day):
    year = int(day[:4])
    if day[4:] < "0501":
        return str(year - 1) + "0630"
    if day[4:] < "0901":
        return str(year - 1) + "1231"
    return str(year) + "0630"


def load(name, period, inventory):
    path = reports.file(name, period)
    expect = inventory.loc[(period, name)]
    require(sha256(path.read_bytes()).hexdigest() == expect.sha256, "财报快照发生变化")
    rows = pd.read_parquet(path)
    require(len(rows) == expect.rows and rows.end_date.eq(period).all(), "财报数据不全")
    return rows


def period_data(period, inventory):
    disc = load("disclosure", period, inventory).dropna(subset=["actual_date"])
    inc = load("income", period, inventory)
    inc = inc[inc.report_type == "1"].dropna(subset=["f_ann_date", "ann_date"]).copy()
    inc["company_sales"] = inc.revenue.fillna(inc.total_revenue)
    inc = inc[np.isfinite(inc.company_sales) & (inc.company_sales > 0)]
    inc = inc.merge(
        disc[["ts_code", "actual_date"]], on="ts_code", validate="many_to_one"
    )
    inc["announced"] = inc[["actual_date", "ann_date", "f_ann_date"]].max(axis=1)
    inc = inc[(inc.announced > period) & (inc.announced.str.fullmatch(r"\d{8}"))]
    # 同日披露的多版本营收若冲突，不能用较晚修订去挑当时的口径。
    inc = inc[inc.announced.eq(inc.groupby("ts_code").announced.transform("min"))]
    conflict = inc.groupby("ts_code").company_sales.transform("nunique") > 1
    inc = inc[~conflict].drop_duplicates("ts_code")
    d = pd.concat([load(k, period, inventory) for k in ("P", "I")], ignore_index=True)
    d = d[(d.bz_sales > 0) & np.isfinite(d.bz_sales) & d.curr_type.eq("CNY")].copy()
    d = d.merge(
        inc[["ts_code", "company_sales", "announced", "actual_date"]],
        on="ts_code",
        validate="many_to_one",
    )
    d["ratio"] = d.bz_sales / d.company_sales
    d = d[(d.ratio <= 1.01) & (d.ratio > 0)].copy()
    d["bz_item"] = d.bz_item.str.strip()
    return d.rename(columns={"ts_code": "code", "end_date": "period"})


def amounts():
    inventory = pd.read_csv(
        reports.CACHE / "inventory.csv", dtype={"period": str}
    ).set_index(["period", "source"])
    periods = sorted(
        {
            window(day)
            for day in pd.read_csv(OUT / "market_days.csv", dtype={"day": str}).day
        }
    )
    require(set(periods) <= set(reports.PERIODS), "财报缺期")
    data = pd.concat(
        [period_data(period, inventory) for period in periods], ignore_index=True
    )
    csv(
        "filings/coverage.csv",
        data.groupby("period")
        .agg(confirmed=("code", "nunique"), items=("code", "size"))
        .reset_index(),
    )
    return data


def assignments(data):
    source, keep, _, _ = themes.source()
    items = data.groupby("code").bz_item.unique().to_dict()
    terms = []
    rows = []
    for k, (ticker, name) in enumerate(keep):
        keys = labels.keys(source, name)
        terms.append(
            dict(
                k=k,
                code=ticker,
                concept=name,
                terms="、".join(keys),
                exact="、".join(labels.EXACT.get(name, ())),
            )
        )
        checked = {}
        for code in sorted(source.CM[name]):
            for label in items.get(code, ()):
                if label not in checked:
                    checked[label] = labels.proof(name, label, keys)
                key = checked[label]
                if key:
                    rows.append((code, label, k, name, key))
    csv("financial_terms.csv", pd.DataFrame(terms))
    mapping = pd.DataFrame(rows, columns=["code", "bz_item", "k", "concept", "hit"])
    found = data.merge(mapping, on=["code", "bz_item"], how="inner")
    found = found.sort_values(
        ["period", "k", "code", "bz_sales", "bz_code", "bz_item"],
        ascending=[True, True, True, False, False, True],
        kind="stable",
    )
    require(not found.empty and found.bz_sales.gt(0).all(), "主营科目未匹配")
    csv(
        "financial_matches.csv",
        found.groupby(["k", "concept", "bz_item", "hit"])
        .agg(
            stocks=("code", "nunique"),
            records=("code", "size"),
            max_ratio=("ratio", "max"),
        )
        .reset_index(),
    )
    # 行业与产品有交叉，同一概念下只认最大单项，绝不把两张表相加。
    m = found.drop_duplicates(["period", "k", "code"])
    require(m.ratio.between(0, 1.01).all(), "分项比例超过合并营收")
    return m


def ranked(evidence, candidates):
    """仅计算当时已有披露的企业数与收入名次。候选表须先核实在该概念内。"""
    base = ["period", "k", "code"]
    r = candidates.merge(evidence, on=base, how="inner", validate="many_to_one")
    r = r[r.announced < r.day].copy().reset_index(drop=True)
    r["sales_rank"] = r["comparables"] = 0
    groups = evidence.sort_values(
        ["bz_sales", "code"], ascending=[False, True]
    ).groupby(["period", "k"], sort=False)
    rank = np.zeros(len(r), np.int32)
    size = np.zeros(len(r), np.int32)
    for key, sub in r.groupby(["period", "k"], sort=False):
        universe = groups.get_group(key)
        announced = universe.announced.to_numpy(dtype=np.int32)
        days = sub.day.to_numpy(dtype=np.int32)
        loc = {c: i for i, c in enumerate(universe.code)}
        before = sub.code.map(loc).to_numpy(dtype=np.int32)
        size[sub.index] = np.searchsorted(np.sort(announced), days, side="left")
        rank[sub.index] = np.sum(
            (announced[None, :] < days[:, None])
            & (np.arange(len(announced))[None, :] <= before[:, None]),
            axis=1,
        )
    r["sales_rank"] = rank
    r["comparables"] = size
    r["sales_cut"] = np.where(size >= 5, np.minimum(3, (size + 9) // 10), 0)
    r["is_main"] = r.ratio >= 0.10
    r["is_front"] = rank <= r.sales_cut
    require(
        ((rank > 0) & (size >= rank)).all() and (r.announced < r.day).all(),
        "时点排名无效",
    )
    return r


def main():
    check()
    evidence = assignments(amounts())
    evidence.to_parquet(OUT / "financial_evidence.parquet", index=False)
    raw = pd.read_parquet(OUT / "universe.parquet")
    pairs = pd.read_parquet(OUT / "proof.parquet", columns=["rid", "code", "k"])
    pairs["day"] = raw.day.to_numpy()[pairs.rid.to_numpy()]
    pairs["period"] = pairs.day.map(window)
    ranked_rows = ranked(evidence, pairs)
    ranked_rows.to_parquet(OUT / "financial_ranks.parquet", index=False)
    summary = dict(
        evidence=len(evidence),
        unique_labels=int(evidence.bz_item.nunique()),
        stocks=int(evidence.code.nunique()),
        concepts=int(evidence.k.nunique()),
        matched=len(ranked_rows),
        main=int(ranked_rows.is_main.sum()),
        secondary=int((~ranked_rows.is_main & ranked_rows.is_front).sum()),
        triggered=int((ranked_rows.is_main | ranked_rows.is_front).sum()),
    )
    save("financial_coverage.json", summary)
    print(summary, flush=True)


if __name__ == "__main__":
    main()

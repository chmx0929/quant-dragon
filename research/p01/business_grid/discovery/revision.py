"""重放财报原件金额与数据商不一致时的影响。全部另存，保留旧结果供差异核对。"""

from contextlib import contextmanager
from importlib import import_module
from unittest.mock import patch
from time import perf_counter
import sys


import pandas as pd
import numpy as np

from . import (
    bank,
    blend_grid as bg,
    earnings,
    filing_verify as fv,
    gross,
    lagged,
    panel,
    plans,
    prior_features as pf,
)
from .common import init, dump, table, digest
from ..settings import require


def location():
    return gross.DIR / "revision"


def ledger():
    dst = location() / "filings"
    src = earnings.DIR / "receipts.parquet"
    evidence = gross.DIR / "pilots/citations.csv"
    refs = pd.read_csv(evidence, dtype=dict(period=str), float_precision="round_trip")
    rows = refs[refs.amended.eq(True)].drop_duplicates(["code", "period", "item"])
    require(
        len(rows) == 1 and rows.iloc[0]["hash"].startswith(fv.STEEL_HASH),
        "报告来源变更",
    )
    z = pd.read_parquet(src)
    record = rows.iloc[0]
    mask = (
        z.code.eq(record.code)
        & z.period.eq(record.period)
        & z.bz_item.eq(record["item"])
    )
    require(
        mask.sum() == 1 and z.loc[mask, "bz_sales"].iloc[0] == record.amount,
        "调整的凭据不唯一",
    )
    row = z.loc[mask].iloc[0]
    require(
        record.verified_amount == fv.STEEL_SALES
        and row.company_sales == 12752268662.43
        and int(row.announced) == int(record.actual_date) == 20240830,
        "分项日期或金额不符",
    )
    z.loc[mask, "bz_sales"] = record.verified_amount
    z.loc[mask, "ratio"] = record.verified_amount / row.company_sales
    table(dst / "receipts.parquet", z)
    meta = dict(
        code=row.code,
        period=row.period,
        source=record.link,
        before=row.bz_sales,
        after=record.verified_amount,
        ratio_before=row.ratio,
        ratio_after=record.verified_amount / row.company_sales,
        previous=digest(src),
        sha256=digest(dst / "receipts.parquet"),
    )
    dump(dst / "summary.json", meta)
    a = panel.assets()
    orig = lagged.Book(a.p)
    with patch.object(earnings, "DIR", dst):
        alt = lagged.Book(a.p)
    days = 0
    ranks = []
    for day in a.p.days[a.begin : a.stop]:
        if lagged.receipts.window(day) != row.period or day <= row.announced:
            continue
        days += 1
        x = orig.by_day(day)
        y = alt.by_day(day)
        require(np.array_equal(x, y), "修订使财务归属改变，必须重建同伴分类")
        ranks.append(
            [
                day,
                *[
                    int(
                        (
                            f.loc[f.announced.lt(day) & f.k.eq(row.k)].code.values
                            == row.code
                        ).argmax()
                    )
                    + 1
                    for f in [orig.groups[row.period], alt.groups[row.period]]
                ],
            ]
        )
    require(days > 0 and all(v[1] == v[2] for v in ranks), "公司分项排名发生变化")
    table(dst / "rank.csv", pd.DataFrame(ranks, columns=["day", "before", "after"]))
    print("alignment", days, meta, flush=True)


def technical():
    a = panel.assets()
    folder = location()
    original = bg.entries
    output = []
    with lagged.alternate(a), patch.object(plans, "DIR", folder / "entries_lagged"):
        for mode in pf.ELIGIBLE:
            plans.create(a, mode, "all")
            before = original(mode, "all", "lagged")
            recent = folder / "entries_lagged/all" / mode
            diff = np.load(before / "selected.npy", mmap_mode="r") != np.load(
                recent / "selected.npy", mmap_mode="r"
            )
            rank = pd.read_csv(recent / "rules.csv").ranking
            changed, t = np.nonzero(diff)
            require(rank.iloc[changed].eq("业务加权").all(), "非业务评分发生变化")
            for name in ("theme", "wave", "quality"):
                with (
                    np.load(before / "tags.npz") as b,
                    np.load(recent / "tags.npz") as c,
                ):
                    require(np.array_equal(b[name], c[name]), "归属变动")
            output.append(
                dict(
                    mode=mode,
                    total=int(diff.sum()),
                    rules=len(np.unique(changed)),
                    days=len(np.unique(t)),
                )
            )
    table(folder / "lagged_difference.csv", pd.DataFrame(output))
    print(output, flush=True)


@contextmanager
def revised():
    with patch.object(earnings, "DIR", location() / "filings"):
        yield


@contextmanager
def view():
    folder = location()
    prior = bg.entries

    def entries(mode, scope, kind):
        if kind in ("lagged", "warm", "mix", "locked"):
            return folder / ("entries_" + kind) / scope / mode
        return prior(mode, scope, kind)

    with revised(), patch.object(bg, "entries", entries):
        yield


def compare():
    started = perf_counter()
    with bg.active("lagged"):
        b = bank.restore("menu")
        info = []
        with view():
            data = bank.create(b.a, b.book)
            for (kind, mode), part in b.book.groupby(["kind", "mode"]):
                ii = part.index.to_numpy()
                updated = data.picks[ii] != b.picks[ii]
                changed = np.flatnonzero(updated.any(axis=1))
                info.append(
                    dict(
                        kind=kind,
                        mode=mode,
                        entries=len(part),
                        updated=int(updated.sum()),
                        profiles=len(changed),
                        ids=" ".join(str(u) for u in ii[changed]),
                    )
                )
            summary = pd.DataFrame(info)
            print(summary.drop(columns="ids").to_string(index=False), flush=True)
            table(location() / "differences.csv", summary)
            for exp in (14, 30, 259, 567):
                require(np.array_equal(b.picks[exp], data.picks[exp]), "核心模板变动")
            bank.store_set(data, "menu_corrected", len(data.book))
        print("ok", round(perf_counter() - started, 1), flush=True)


def main():
    init()
    task = sys.argv.pop(1)
    if task == "base":
        ledger()
        with revised():
            technical()
    elif task in ("extended_ml", "gross_ml", "refit"):
        with revised(), patch.object(gross, "DIR", location()):
            import_module("." + task, __package__).main()
    elif task == "compare":
        compare()
    else:
        raise ValueError(task)


if __name__ == "__main__":
    main()

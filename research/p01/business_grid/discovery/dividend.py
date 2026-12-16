"""按除权日取得实施记录。输出按股票代码和除权日唯一键核对的现金与股份台账。"""

from concurrent.futures import ThreadPoolExecutor
import json
import numpy as np
import pandas as pd
from research.p01.verify_online import PRICE
from .common import ROOT, digest, table, dump, init
from .inputs import query
from ..settings import START, END, require

DIR = ROOT / "dividends"
FIELDS = "ts_code,end_date,ann_date,div_proc,stk_div,stk_bo_rate,stk_co_rate,cash_div,cash_div_tax,record_date,ex_date,pay_date,div_listdate,imp_ann_date"


def retrieve(day):
    path = DIR / "source" / (day + ".parquet")
    signature = path.with_suffix(".json")
    if path.is_file() and signature.is_file():
        record = json.loads(signature.read_bytes())
        require(digest(path) == record["sha256"], "分红缓存变化")
        return record
    f = query("dividend", ex_date=day, fields=FIELDS)
    if f.empty:
        f = pd.DataFrame(columns=FIELDS.split(","))
    require(
        tuple(f) == tuple(FIELDS.split(","))
        and f.ex_date.eq(day).all()
        and len(f) < 2000,
        "分红日期或页数错误 " + day,
    )
    table(path, f)
    info = dict(day=day, n=len(f), sha256=digest(path))
    dump(signature, info)
    return info


def consolidate(records, codes, days, factor):
    table(DIR / "log.csv", pd.DataFrame(records))
    data = pd.concat(
        [
            pd.read_parquet(DIR / "source" / (row["day"] + ".parquet"))
            for row in records
            if row["n"]
        ],
        ignore_index=True,
    )
    z = data[(data.div_proc == "实施") & data.ts_code.isin(codes)].copy()
    z["j"] = z.ts_code.map({x: i for i, x in enumerate(codes)})
    z["t"] = z.ex_date.map({x: i for i, x in enumerate(days)})
    z["cash"] = z.cash_div_tax.fillna(z.cash_div).fillna(0.0)
    z["stock"] = z.stk_div.fillna(z.stk_bo_rate.fillna(0.0) + z.stk_co_rate.fillna(0.0))
    z["bonus"] = z.stk_bo_rate.fillna(0.0)
    suspects = z.duplicated(["t", "j"], keep=False)
    table(DIR / "duplicates.csv", z[suspects])
    # 多条相同金额的同日方案可能是接口重复。不同金额还需区分特别派息、
    # 汇总行和差异化分红，只有下列核对过的代码日期才允许例外。
    terms = {
        ("600188.SH", "20220714"): (2.0, 0.0),
        ("600188.SH", "20230717"): (4.30, 0.5),
        ("600720.SH", "20240613"): (0.3674, 0.0),
        ("601966.SH", "20240614"): (0.377, 0.0),
        ("600989.SH", "20240724"): (0.3158, 0.0),
        ("002352.SZ", "20241107"): (1.4, 0.0),
        ("603259.SH", "20250521"): (1.33169, 0.0),
        ("601966.SH", "20250710"): (0.084, 0.0),
        ("000615.SZ", "20251229"): (0.0, 0.1),
        ("002043.SZ", "20260601"): (0.312, 0.0),
    }
    z = z.sort_values(["t", "j", "imp_ann_date", "stock"]).drop_duplicates(
        ["t", "j", "cash", "stock", "bonus"], keep="last"
    )
    for (code, day), group in z[z.duplicated(["t", "j"], False)].groupby(
        ["ts_code", "ex_date"]
    ):
        require((code, day) in terms, "未核对的多方案 " + code + " " + day)
        cash, stock = terms[(code, day)]
        require(
            np.isclose(group.cash.sum(), cash) or np.isclose(group.cash, cash).any(),
            "分红合计异常",
        )
        row = group.index[np.flatnonzero(np.isclose(group.stock, stock))[-1]]
        z.loc[row, "cash"] = cash
        z = z.drop(group.index[group.index != row])
    require(not z.duplicated(["t", "j"]).any(), "除权日重复方案需复核")
    require(
        z.ex_date.gt(z.record_date).all() and z.imp_ann_date.le(z.ex_date).all(),
        "公告或登记日晚于除权",
    )
    changes = np.abs(np.diff(factor, axis=0, prepend=np.nan)) > 1.0e-9
    keep = (np.array(days) >= START) & (np.array(days) <= END)
    changes[~keep] = False
    z["matched"] = changes[z.t, z.j]
    changes[z.t, z.j] = False
    t, j = np.where(changes)
    residual = pd.DataFrame(
        dict(
            t=t,
            j=j,
            day=np.array(days)[t],
            code=np.array(codes)[j],
            ratio=factor[t, j] / factor[t - 1, j],
        )
    )
    table(DIR / "factor_residual.csv", residual)
    table(DIR / "ledger.parquet", z)
    meta = dict(
        days=len(records),
        fetched=len(data),
        rows=len(z),
        matched=int(z.matched.sum()),
        missing=int(len(residual)),
        cash=int((z.cash > 0).sum()),
        stock=int((z.stock > 0).sum()),
        no_pay_date=int(((z.cash > 0) & z.pay_date.isna()).sum()),
        no_list_date=int(((z.stock > 0) & z.div_listdate.isna()).sum()),
        sha256=digest(DIR / "ledger.parquet"),
    )
    dump(DIR / "summary.json", meta)
    print(meta, flush=True)


def main():
    init()
    with np.load(PRICE, allow_pickle=False) as p:
        dates = p["days"].tolist()
        codes = p["codes"].tolist()
    days = [d for d in dates if START <= d <= END]
    records = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for i, record in enumerate(pool.map(retrieve, days)):
            records.append(record)
            if (i + 1) % 80 == 0:
                print(record["day"], i + 1, len(days), flush=True)
    from ..peers import load_panel

    p, _ = load_panel()
    require(dates == p.days and np.array_equal(p.codes, codes), "日历失配")
    consolidate(records, codes, dates, p.factor)


if __name__ == "__main__":
    main()

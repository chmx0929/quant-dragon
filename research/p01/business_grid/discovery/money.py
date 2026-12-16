"""按自然交易日补齐 A 股资金流数据。日线盘后接口在次一交易日才进分类。"""

import json
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter
import pandas as pd

from ..settings import require, END
from . import inputs, semantic, vintage, prior_input, panel
from .common import table, dump, digest, init

DIR = semantic.DIR / "money"
FIELDS = "ts_code,trade_date,buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount,net_mf_amount"


def read(day):
    path = DIR / "daily" / (day + ".parquet")
    meta = path.with_suffix(".json")
    if path.is_file() and meta.is_file():
        row = json.loads(meta.read_bytes())
        require(row["sha256"] == digest(path), "分日资金数据指纹变化")
        return row
    vintage.throttle()
    q = inputs.query("moneyflow", trade_date=day, fields=FIELDS, limit=6000)
    require(
        set(q) == set(FIELDS.split(","))
        and q.ts_code.is_unique
        and 1000 < len(q) < 6000
        and q.trade_date.eq(day).all(),
        "资金流有缺口或截断 " + day,
    )
    keep = q.ts_code.str.match("^(?:60[0135][0-9]{3}[.]SH|00[0123][0-9]{3}[.]SZ)$")
    panel0 = q.loc[keep].sort_values("ts_code")
    table(path, panel0)
    record = dict(
        day=day,
        raw=len(q),
        stored=len(panel0),
        empty=int(panel0.net_mf_amount.isna().sum()),
        sha256=digest(path),
    )
    dump(meta, record)
    return record


def work(day):
    try:
        return read(day)
    except Exception as e:
        return dict(day=day, error=type(e).__name__)


def main():
    init()
    dates = prior_input.calendar().trade_date.to_list()
    a = panel.assets(False)
    recent = a.p.days[: a.stop]
    days = sorted(set(dates + recent))
    require(days[-1] == END and len(days) == 1484 + 1192, "日期重叠异常")
    ordered = list(reversed(days))
    start = perf_counter()
    records = []
    errors = []
    with ThreadPoolExecutor(4) as workers:
        for n, r in enumerate(workers.map(work, ordered), 1):
            if "error" in r:
                errors.append(r)
                print("problem", r, flush=True)
            else:
                records.append(r)
            require(len(errors) < 10, "资金流接口异常，停止补拉")
            if n % 100 == 0:
                print(
                    "daily",
                    n,
                    len(days),
                    len(errors),
                    round(perf_counter() - start, 1),
                    flush=True,
                )
    z = pd.DataFrame(records).sort_values("day")
    table(DIR / "inventory.csv", z)
    info = dict(
        available=len(z),
        requested=len(days),
        errors=errors,
        raw=int(z.raw.sum()),
        main=int(z.stored.sum()),
        missing=int(z["empty"].sum()),
        sha256=digest(DIR / "inventory.csv"),
    )
    dump(DIR / "sources.json", info)
    print(info, flush=True)
    require(not errors and len(z) == len(days), "资金流日期缺失")


if __name__ == "__main__":
    main()

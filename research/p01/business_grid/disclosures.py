"""只读拉取上市公司按产品和行业披露的主营、同期合并营收、实际披露日。"""

from datetime import datetime
from hashlib import sha256
from time import sleep
from zoneinfo import ZoneInfo

import pandas as pd

from .settings import OUT, check, csv, require

CACHE = OUT / "filings"
PERIODS = (
    "20201231",
    *(str(y) + d for y in range(2021, 2026) for d in ("0630", "1231")),
    "20260630",
)
BUSINESS = "ts_code,end_date,bz_item,bz_code,bz_sales,curr_type,update_flag"
REQUESTS = {
    "P": ("fina_mainbz_vip", BUSINESS, {"type": "P"}),
    "I": ("fina_mainbz_vip", BUSINESS, {"type": "I"}),
    "income": (
        "income_vip",
        "ts_code,ann_date,f_ann_date,end_date,report_type,revenue,total_revenue,update_flag",
        {"report_type": "1"},
    ),
    "disclosure": ("disclosure_date", "ts_code,end_date,actual_date", {}),
}


def client():
    import tushare as ts
    from config.settings import tushare_token
    from datahub.rate_limit import _Wrapped

    # 显式传给项目数据商，避免 set_token 写入用户主目录。
    return _Wrapped(ts.pro_api(token=tushare_token(), timeout=40), 0)


def fetch(api, name, period):
    method, fields, params = REQUESTS[name]
    args = dict(params, fields=fields)
    args["end_date" if name == "disclosure" else "period"] = period
    get = getattr(api, method)
    offset = 0
    limit = 5000
    previous = None
    chunks = []
    for page in range(100):
        for attempt in range(4):
            try:
                block = get(offset=offset, limit=limit, **args)
                break
            except Exception as e:
                if attempt == 3 or "权限" in str(e):
                    raise RuntimeError(
                        f"{method} {period} {page} {type(e).__name__}"
                    ) from None
                sleep(2**attempt)
        if block.empty:
            require(previous is None, "页边界不连续")
            break
        require(set(fields.split(",")) == set(block.columns), "接口字段变化")
        require(block.end_date.eq(period).all(), "报告期不一致")
        if previous is not None:
            require(block.iloc[0].fillna("").tolist() == previous, "财报分页发生跳行")
            if len(block) == 1:
                break
        chunks.append(block.iloc[1:] if previous is not None else block)
        if len(block) < limit:
            break
        previous = block.iloc[-1].fillna("").tolist()
        offset += len(block) - 1
    else:
        raise RuntimeError("未到最后一页")
    require(len(chunks) > 0, "报告期数据为空")
    d = pd.concat(chunks, ignore_index=True)
    if name in ("P", "I"):
        require(d.bz_code.eq(name).all(), "主营类别混杂")
    return d


def file(name, period):
    return CACHE / f"{period}_{name}.parquet"


def main():
    check()
    CACHE.mkdir(parents=True, exist_ok=True)
    api = None
    metadata = []
    for period in PERIODS:
        for name in REQUESTS:
            path = file(name, period)
            if not path.exists():
                if api is None:
                    api = client()
                data = fetch(api, name, period)
                tmp = path.with_suffix(".tmp")
                data.to_parquet(tmp, index=False, compression="zstd")
                tmp.replace(path)
            else:
                data = pd.read_parquet(path)
            record = dict(
                period=period,
                source=name,
                rows=len(data),
                companies=data.ts_code.nunique(),
                duplicates=data.duplicated().sum(),
                captured=datetime.fromtimestamp(
                    path.stat().st_mtime, ZoneInfo("Asia/Shanghai")
                ).isoformat(timespec="seconds"),
                sha256=sha256(path.read_bytes()).hexdigest(),
            )
            metadata.append(record)
            print(
                period,
                name,
                len(data),
                record["companies"],
                record["duplicates"],
                flush=True,
            )
            csv("filings/inventory.csv", pd.DataFrame(metadata))


if __name__ == "__main__":
    main()

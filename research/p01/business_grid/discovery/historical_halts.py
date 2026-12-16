"""扩展期的开盘停牌记录，仅读取并缓存到隔离研究目录。"""

import pandas as pd
from . import vintage
from .common import table, dump, digest, init
from ..settings import require


def run():
    init()
    vintage.SERIES["suspend_d"] = (
        "ts_code,trade_date,suspend_timing,suspend_type",
        3800,
    )
    chunks = []
    for a, b in vintage.intervals(vintage.START, vintage.END, 45):
        path = vintage.SRC / "suspend_d" / (a + ".parquet")
        if path.exists():
            z = pd.read_parquet(path)
        else:
            z = vintage.page(
                "suspend_d", a, dict(start_date=a, end_date=b, suspend_type="S")
            )
            table(path, z)
        require(
            z.suspend_type.eq("S").all() and z.trade_date.between(a, b).all(),
            "停牌口径变化",
        )
        chunks.append(z)
    dest = vintage.DIR / "halts.parquet"
    df = pd.concat(chunks, ignore_index=True)
    table(dest, df)
    data = dict(
        rows=len(df),
        first=df.trade_date.min(),
        last=df.trade_date.max(),
        pieces=len(chunks),
        sha256=digest(dest),
    )
    dump(vintage.DIR / "halts.json", data)
    print(data)


if __name__ == "__main__":
    run()

"""只给研究特征补取 2022 年以前的官方限价。绝不回写价格面板。"""

from concurrent.futures import ThreadPoolExecutor
import json
import numpy as np
import pandas as pd
from online.p01.roles_data import regular
from ..settings import START, require
from ..peers import load_panel
from .common import ROOT, table, init, digest, dump
from .inputs import query

DIR = ROOT / "inputs" / "warm"


def one(day):
    path = DIR / (day + ".parquet")
    if not path.exists():
        rows = []
        for n in range(8):
            df = query(
                "stk_limit",
                trade_date=day,
                limit=4000,
                offset=4000 * n,
                fields="trade_date,ts_code,up_limit,down_limit",
            )
            if len(df):
                rows.append(df)
            if len(df) < 4000:
                break
        frame = pd.concat(rows, ignore_index=True)
        require(
            frame.ts_code.is_unique
            and frame.trade_date.eq(day).all()
            and len(frame) > 3000,
            "预热价格边界取数不完整 " + day,
        )
        table(path, frame)
    return pd.read_parquet(path, use_threads=False).set_index("ts_code")


def apply(p):
    file = DIR / "limits.npz"
    n = p.pos[START]
    need = json.loads((DIR / "manifest.json").read_bytes())
    require(need["sha256"] == digest(file), "预热价格文件变更")
    with np.load(file, allow_pickle=False) as src:
        require(
            np.array_equal(src["days"], p.days[:n])
            and np.array_equal(src["codes"], p.codes),
            "预热顺序错误",
        )
        p.ceiling[:n] = src["high"]
        p.floor[:n] = src["low"]
        p.bounded[:n] = regular(p.ceiling[:n], p.floor[:n])
    require(
        (p.bounded[:n] & p.available[:n]).sum() > p.available[:n].sum() * 0.99,
        "预热覆盖不足",
    )
    return p


def main():
    init()
    p, _ = load_panel()
    n = p.pos[START]
    days = p.days[:n]
    high = np.full(p.close[:n].shape, np.nan)
    low = high.copy()
    with ThreadPoolExecutor(max_workers=2) as ex:
        for i, frame in enumerate(ex.map(one, days)):
            aligned = frame.reindex(p.codes)
            high[i] = aligned.up_limit
            low[i] = aligned.down_limit
            if i % 40 == 0:
                print(i, n, len(frame), flush=True)
    time_ok = np.isfinite(high) & np.isfinite(low)
    regular0 = regular(high, low)
    live = p.available[:n]
    missing = np.argwhere(live & ~time_ok)
    bad = (
        live
        & regular0
        & ((p.close[:n] > high + 0.00001) | (p.close[:n] < low - 0.00001))
    )
    preview = pd.DataFrame(
        [dict(day=days[t], code=p.codes[j]) for t, j in missing],
        columns=["day", "code"],
    )
    table(DIR / "missing.csv", preview)
    path = DIR / "limits.npz"
    np.savez_compressed(path, days=days, codes=p.codes, high=high, low=low)
    doc = dict(
        start=days[0],
        end=days[-1],
        days=n,
        observed=int(live.sum()),
        regular=int((regular0 & live).sum()),
        missing=len(missing),
        bad=int(bad.sum()),
        sha256=digest(path),
    )
    dump(DIR / "manifest.json", doc)
    print(doc)
    require(not bad.any(), "价格越界")
    apply(p)


if __name__ == "__main__":
    main()

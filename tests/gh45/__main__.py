"""复算两段独立起点的逐日市场、申报、卖因、成交、分账和组合净值。"""

from __future__ import annotations

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import numpy as np
import pandas as pd

from . import parallel

BASE = Path(__file__).resolve().parent
EXPECTED = "c176da9b54135a512d8d51117ddf2942da1744b35203e2bfeb3245e3e76177e2"
SOURCE = "0dd6396416a01648271924e5a4001d8bc25b90dd6c84582c218b50fe53b50415"


def load():
    content = (BASE / "benchmark.zip").read_bytes()
    if sha256(content).hexdigest() != EXPECTED:
        raise ValueError("GH45 验证包已变")
    with ZipFile(BytesIO(content)) as z:
        tables = {
            k: pd.read_csv(z.open(k + ".csv"))
            for k in ("nav", "orders", "plans", "triggers", "deals")
        }
        with np.load(BytesIO(z.read("inputs.npz")), allow_pickle=False) as f:
            return dict(f), tables


def verify():
    if not __debug__:
        raise RuntimeError("不能关闭断言")
    data, tables = load()
    stats = parallel.metrics(data)
    totals = {}
    for start in (20230410, 20250116):
        totals[start] = parallel.compare(data, stats, tables, start)
    return totals


if __name__ == "__main__":
    print("GH45 离线复核通过", verify())

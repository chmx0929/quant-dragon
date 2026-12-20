"""仅取原首名已知之后的逐日行情。14 时 45 分的观察量不依赖之后的数据质量。"""

from __future__ import annotations
from functools import lru_cache
from collections import Counter, defaultdict
import hashlib

import numpy as np
import pandas as pd
from .config import panel, read, base, write
from .verify import minute_book

BEFORE, CALL, AMAX, AMIN, PRICE, HIGH, LOW, OPEN_H, OPEN_L, UNTIL, ALL_OK, SOURCE = (
    range(12)
)
AGE = 9


def fields(raw, q, source):
    out = np.zeros(12)
    if raw is None or not len(raw):
        return out
    hh, op, hi, lo, cl = raw.T
    out[SOURCE] = source
    positive = (
        (lo > 0)
        & (hi >= np.maximum(op, cl))
        & (lo <= np.minimum(op, cl))
        & (hi <= q[5])
        & (lo >= q[6])
    )
    # 提前决策只读 14:45 及更早的已经结束的分钟。不能用日线吻合程度决定是否发单。
    cutoff = np.flatnonzero(positive & (hh == 1445))
    prior = positive & (hh <= 1445) & (hh >= 930)
    if len(cutoff) == 1 and np.sum(prior) > 0:
        out[PRICE] = cl[cutoff[0]]
        out[HIGH], out[LOW] = np.max(hi[prior]), np.min(lo[prior])
    if hh[0] == 930 and positive[0] and op[0] == q[1]:
        out[OPEN_H], out[OPEN_L] = hi[0], lo[0]
    # 只给已报单的事后成交做检查。14:50 撤单，基准把 14:49 及以前算入。
    before = positive & (hh >= 930) & (hh <= 1449)
    if np.any(before):
        out[BEFORE] = 1
        out[AMAX], out[AMIN] = np.max(hi[before]), np.min(lo[before])
    out[CALL] = int(hh[-1] == 1500 and positive[-1] and hi[-1] == lo[-1] == q[4])
    extended = positive & (hh >= 930) & (hh <= 1451)
    if np.any(extended):
        out[UNTIL] = np.max(hi[extended])
    out[ALL_OK] = int(
        np.all(np.diff(hh) > 0)
        and positive.all()
        and op[0] == q[1]
        and hi.max() == q[2]
        and lo.min() == q[3]
        and cl[-1] == q[4]
    )
    return out


def archived(code, d):
    path = panel.DATA / "minute" / code / f"{d}.npz"
    if not path.exists():
        return None
    with np.load(path, allow_pickle=False) as z:
        assert str(z["day"]) == str(d) and str(z["code"]) == code
        o = np.column_stack([z["minute"], z["ohlc"]])
        return o[z["volume"] > 0]


def local(code, requested):
    """仅补 2022 年起封存分钟缺口。不取快照之外日期，也不改写原文件。"""
    path = panel.ROOT / "data/minute/by_stock" / (code.replace(".", "_") + ".parquet")
    if not path.exists():
        return {}
    tab = pd.read_parquet(
        path, columns=["ts_code", "trade_time", "open", "high", "low", "close", "vol"]
    )
    dates = pd.to_datetime(tab["trade_time"], format="%Y-%m-%d %H:%M:%S")
    d = dates.dt.year * 10000 + dates.dt.month * 100 + dates.dt.day
    kept = d.isin(requested) & (tab.vol > 0)
    assert (tab.ts_code[kept] == code).all()
    dd = dates[kept]
    raw = np.column_stack(
        [
            dd.dt.hour * 100 + dd.dt.minute,
            np.rint(
                tab.loc[kept, ["open", "high", "low", "close"]].to_numpy(float) * 100
            ),
        ]
    ).astype("i4")
    out = {}
    for day in np.unique(d[kept]):
        b = raw[d[kept].to_numpy() == day]
        out[int(day)] = b[np.argsort(b[:, 0])]
    return out


@lru_cache(1)
def build():
    x = read()
    p = base(x)
    source = minute_book()
    result = np.zeros((len(p), AGE + 1, 12))
    missing = defaultdict(set)
    lookup = {}
    for t in np.flatnonzero((p[:, 0] != 0) & (x.days >= 20190101)):
        i = abs(int(p[t, 0]))
        src, j = x.bars.index[i]
        code = str(x.stocks[i])
        for h in range(1, min(AGE + 1, len(p) - t)):
            d = int(x.days[t + h])
            key = code + "_" + str(d)
            if key not in lookup:
                raw = source.get(key)
                src_id = 1
                if raw is None:
                    raw = archived(code, d)
                    src_id = 2
                lookup[key] = [raw, src_id, []]
                if raw is None and d >= 20220101:
                    missing[code].add(d)
            lookup[key][2].append((t, h, src + h, j))
    for code, dates in missing.items():
        for d, raw in local(code, dates).items():
            lookup[code + "_" + str(d)][:2] = [raw, 3]
    counts = Counter()
    raw_hash = hashlib.sha256()
    trunc = 0
    for key, (raw, src_id, links) in sorted(lookup.items()):
        if raw is not None:
            raw_hash.update(key.encode())
            raw_hash.update(raw.astype("<i8").tobytes())
        year = int(key[-8:-4])
        q = x.bars.values[links[0][2], links[0][3]]
        row = fields(raw, q, src_id)
        if raw is not None:
            # 遮挡后续所有分钟和当日最高、最低、收盘，14:45 观察量不变。
            past = q.copy()
            past[2:5] = np.nan
            z = fields(raw[raw[:, 0] <= 1445], past, src_id)
            np.testing.assert_array_equal(
                row[PRICE : OPEN_L + 1], z[PRICE : OPEN_L + 1]
            )
            trunc += 1
        counts[(year, "total")] += 1
        counts[(year, ["none", "release", "archived", "local"][int(row[SOURCE])])] += 1
        counts[(year, "observed")] += int(row[PRICE] > 0)
        counts[(year, "call")] += int(row[CALL])
        counts[(year, "coherent")] += int(row[ALL_OK])
        for t, h, k, j in links:
            assert np.array_equal(x.bars.values[k, j], q, equal_nan=True)
            result[t, h] = row
    names = [
        "total",
        "none",
        "release",
        "archived",
        "local",
        "observed",
        "call",
        "coherent",
    ]
    rows = [
        dict(year=y, **{k: counts[y, k] for k in names})
        for y in sorted(set(q[0] for q in counts))
    ]
    print("分钟资料", len(lookup), "截断复核", trunc, raw_hash.hexdigest())
    return result, rows, raw_hash.hexdigest()


if __name__ == "__main__":
    _, rows, digest = build()
    print(write("minute_coverage", rows))

"""按候选、信号日和锁定归属生成可达成交表。现金路径只经过实际成交。"""

from types import SimpleNamespace
import numpy as np
from numba import njit
from . import plans, recipes, exits
from .common import digest
from ..settings import require, SIDE
import json


def candidates(a, q, root):
    meta = json.loads((root / "status.json").read_bytes())
    require(
        meta["sha256"] == digest(root / "selected.npy")
        and meta["tags"] == digest(root / "tags.npz"),
        "首选矩阵指纹不一致",
    )
    selected = np.load(root / "selected.npy", mmap_mode="r")
    require(selected.shape[1] == a.stop - a.begin, "首选日历不一致")
    with np.load(root / "tags.npz") as src:
        k = src["theme"]
        w = src["wave"]
    return pack(a, q, selected, k, w, meta["pool"])


def pack(a, q, selected, k, w, scope):
    N = a.stop - a.begin
    places = np.zeros((N, len(a.p.codes)), np.bool_)
    for t in range(N - 1):
        row = selected[:, t]
        places[t, row[row >= 0]] = True
    places &= q.gap[a.begin + 1 : a.stop + 1] < max(recipes.GAPS)
    days, col = np.nonzero(places)
    t = days + a.begin
    require(not getattr(a.risk, scope)[t, col].any(), "风险门漏股")
    require(a.p.available[t, col].all() and q.buy[t + 1, col].all(), "买入无效")
    details = np.column_stack((t, col, k[t, col], w[t, col])).astype(np.int32)
    thresholds = np.array(recipes.GAPS)
    level = np.searchsorted(thresholds, q.gap[t + 1, col], side="right")
    require(level.max() < len(thresholds), "开盘边界错误")
    # -1 是空计划，并将股票索引的 -1 读到专用哨兵列。
    mapping = np.full((N, len(a.p.codes) + 1), -1, np.int32)
    mapping[days, col] = np.arange(len(t), dtype=np.int32)
    return details, level.astype(np.int8), mapping, selected


def annual_cuts(a):
    return np.array(
        [
            np.searchsorted(np.array(a.p.days), f"{year}1231", side="right") - 1
            for year in range(2022, 2026)
        ],
        np.int32,
    )


@njit(cache=True)
def boundary(events, opening, mark, sales, id_table, cuts, side):
    limits = np.empty(len(events), np.int32)
    result = np.ones((len(events), 4), np.float64)
    result[:, 3] = 0.0
    for i in range(len(events)):
        t = events[i, 0]
        last = 0
        for s in range(id_table.shape[1]):
            last = max(last, sales[id_table[i, s]])
        limits[i] = last
        hit = 0
        for day in cuts:
            if t < day < last:
                hit += 1
                if hit > 1:
                    raise ValueError("持仓跨越两个年末，需额外截点")
                result[i, :] = exits.trade_values(
                    events[i], day + 1, opening, mark, day + 1, side
                )
    return result


def create(a, mode, scope, root=None):
    if root is None:
        root = plans.DIR / scope / mode
    book = exits.arrays(a)
    data, level, mapping, selected = candidates(a, book.quotes, root)
    print("reachable", mode, len(data), flush=True)
    grid = exits.grid()
    paths, sales, ids = exits.trade_book(a, book, data, grid)
    cuts = annual_cuts(a)
    marks = boundary(
        data, book.settled.opening, book.settled.mark, sales, ids, cuts, SIDE
    )
    # 账户内下标从回测首日晚起算。停止日等于 N 代表期末尚未卖出。
    return SimpleNamespace(
        a=a,
        mode=mode,
        scope=scope,
        book=book,
        events=data,
        level=level,
        mapping=mapping,
        selected=selected,
        grid=grid,
        curves=paths,
        sale=(sales - a.begin).astype(np.int32),
        ids=ids,
        marks=marks,
        cuts=cuts - a.begin,
    )


def selected_rows(pack, start, end):
    buy = pack.selected[start:end]
    return np.ascontiguousarray(
        pack.mapping[np.arange(buy.shape[1]), buy], dtype=np.int32
    )


@njit(cache=True)
def next_entries(series, thresholds, gate, cap):
    ns = len(series)
    z = np.full(ns + 1, -1, np.int32)
    for i in range(ns - 1, -1, -1):
        evt = series[i]
        z[i] = evt if evt >= 0 and thresholds[evt] <= cap and gate[i] else z[i + 1]
    return z

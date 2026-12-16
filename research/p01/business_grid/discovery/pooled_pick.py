"""从每个历史时点的分布选买点，再对 419 种退出复算。只在训练窗间合成综合分。"""

import argparse
from time import perf_counter
import json
import gc
import numpy as np
import pandas as pd
from . import (
    pooled_sweep as ps,
    blend_grid as bg,
    prior_features as pf,
    recipes,
    exits,
    tradepack,
)
from .common import init, table, dump, digest
from ..settings import require

FORMS = len(recipes.TYPES)
MODES = tuple(pf.ELIGIBLE)
INNER = (
    len(recipes.WINDOWS),
    len(recipes.STRENGTH),
    len(recipes.QUALITY),
    len(recipes.THEMES),
    len(recipes.SORT),
)
SHAPE = (len(MODES), *INNER, ps.M, ps.G)
SIZE = int(np.prod(INNER))
WIDTH = 6
KINDS = ("proxy", "lagged")
METHODS = (
    "综合",
    "仅早期",
    "仅近期",
    "实有涨停",
    "取消扰动",
    "只取期望",
    "只看均值",
    "跨形态",
    "同群优先",
)
KEYS = ["mode", "entry", "market", "cap"]


def inventory(kind, mode):
    folder = ps.config(kind, mode)
    info = json.loads((folder / "summary.json").read_bytes())
    require(
        info["rows"] == ps.N
        and info["paths"] == ps.N * ps.M * ps.G * ps.S
        and info["maximum_error"] < 1.0e-9
        and info["verified"] > 0,
        "分布核验不全",
    )
    members = []
    index = 0
    for x in info["files"]:
        part = folder / ("part_%05d.npy" % x["lo"])
        require(
            x["lo"] == index
            and x["hash"] == digest(part)
            and x["version"] == info["version"],
            "分片错位",
        )
        members.append((index, x["hi"], np.load(part, mmap_mode="r")))
        index = x["hi"]
    require(index == ps.N, "坐标未覆盖")
    return members


def extract(members, first, last):
    slices = [
        a[max(0, first - start) : min(last, end) - start]
        for start, end, a in members
        if start < last and end > first
    ]
    raw = np.concatenate(slices, axis=0) if len(slices) > 1 else slices[0]
    require(len(raw) == last - first, "形态坐标缺失")
    return raw


def values(data, form):
    a = np.empty((WIDTH, *SHAPE), np.float64)
    b = np.empty_like(a)
    start = form * SIZE
    for i, mode in enumerate(MODES):
        for field, kind, cols in [
            (slice(0, 2), "proxy", 2),
            (slice(2, 6), "lagged", 4),
        ]:
            raw = extract(data[kind, mode], start, start + SIZE)
            # 永远不载入 2026 期末分。最后一次排序的截止时间为 2025 年末。
            avg = raw[..., :cols, 0].astype(np.float64)
            variance = raw[..., :cols, 1] - avg * avg
            sd = np.sqrt(np.where(variance < 1.0e-12, 0.0, variance))
            shape = (cols, *SHAPE[1:])
            a[field, i] = np.moveaxis(avg - 0.25 * sd, -1, 0).reshape(shape)
            b[field, i] = np.moveaxis(avg, -1, 0).reshape(shape)
    return a, b


def smoothed(x, q=0.25):
    z = x.copy()
    for i in range(1, z.ndim):
        piece = z.mean(axis=i, keepdims=True, dtype=np.float64).astype(z.dtype)
        z *= 1 - q
        z += piece * q
    return z


def history(year, method):
    # 下标 0 和 1 分别表示 2017—2021、2020—2021。余下依次到 2022、2023、2024、2025 年末。
    require(2022 <= year <= 2026 and method in METHODS, "未经定义的训练年或方法")
    elapsed = year - 2022
    if elapsed == 0 or method == "仅早期":
        h = 1.0
    elif method == "仅近期":
        h = 0.0
    else:
        h = 1.0 / (elapsed + 1)
    raw = {1: h} if method == "实有涨停" else {0: h / 2, 1: h / 2}
    if elapsed:
        raw[1 + elapsed] = 1.0 - h
    return {k: v for k, v in raw.items() if v > 0.0}


def merge(values, w):
    result = None
    for k, a in w.items():
        part = values[k] * a
        if result is None:
            result = part
        else:
            result += part
    return result


def record(mode_score, method, year, k, mean, base):
    q = mode_score[:1] if method == "同群优先" else mode_score
    pos = np.unravel_index(np.argmax(q), q.shape)
    mode, *middle, market, gap = pos
    entry = int(k * SIZE + np.ravel_multi_index(tuple(middle), INNER))
    return dict(
        method=method,
        year=year,
        setup=recipes.TYPES[k],
        mode=MODES[mode],
        entry=entry,
        market=market,
        cap=gap,
        grade=float(q[pos]),
        base=float(base[pos]),
        mean=float(mean[pos]),
    )


def rank(data):
    joint = None
    begin = perf_counter()
    for form in range(FORMS):
        raw, _ = values(data, form)
        if joint is None:
            joint = np.zeros_like(raw, dtype=np.float64)
        joint += raw
    common = smoothed(joint / FORMS)
    del joint
    records = []
    for k in range(FORMS):
        a, avg = values(data, k)
        neighbor = smoothed(a)
        smoothmean = smoothed(avg)
        for year in range(2022, 2027):
            central = history(year, "综合")
            base = merge(a, central)
            expected = merge(neighbor, central)
            mean = merge(avg, central)
            for method in METHODS:
                w = history(year, method)
                b = base if w == central else merge(a, w)
                e = expected if w == central else merge(neighbor, w)
                if method == "取消扰动":
                    q = b
                elif method == "只取期望":
                    q = e
                elif method == "只看均值":
                    q = 0.5 * (mean + merge(smoothmean, w))
                elif method == "跨形态":
                    q = 0.5 * b + 0.375 * e + 0.125 * merge(common, w)
                else:
                    q = 0.5 * (b + e)
                records.append(
                    record(
                        q, method, year, k, mean if w == central else merge(avg, w), b
                    )
                )
        print("rank", k + 1, len(records), round(perf_counter() - begin, 1), flush=True)
    rows = pd.DataFrame(records)
    rows["order"] = (
        rows.groupby(["method", "year"])
        .grade.rank(method="first", ascending=False)
        .astype(int)
    )
    return rows.sort_values(["method", "year", "order"]).reset_index(drop=True)


def pick():
    require(ps.N == FORMS * SIZE and MODES[0] == "priority", "规则枚举错位")
    files = {}
    source = {}
    for kind in KINDS:
        for mode in MODES:
            src = bg.entries(mode, "all", kind)
            require(
                pd.read_csv(src / "rules.csv").equals(recipes.coordinates()),
                "形态坐标不同",
            )
            files[kind, mode] = inventory(kind, mode)
            source[kind + "_" + mode] = digest(ps.config(kind, mode) / "summary.json")
    rules = rank(files)
    path = ps.directory() / "decisions.csv"
    table(path, rules)
    require(len(rules) == len(METHODS) * 5 * 18, "年度决策缺项")
    dump(path.with_suffix(".json"), dict(sources=source, hash=digest(path)))
    print("selected", len(rules), rules[KEYS].drop_duplicates().shape, flush=True)


def selected():
    path = ps.directory() / "decisions.csv"
    info = json.loads(path.with_suffix(".json").read_bytes())
    require(info["hash"] == digest(path), "时点选择文件有变")
    for kind in KINDS:
        for mode in MODES:
            require(
                info["sources"][kind + "_" + mode]
                == digest(ps.config(kind, mode) / "summary.json"),
                "分布源变化",
            )
    return pd.read_csv(path, float_precision="round_trip")


def gather(books, coordinates):
    data = np.full((len(coordinates), WIDTH, ps.S), np.nan, np.float64)
    begin = perf_counter()
    for kind in KINDS:
        early = kind == "proxy"
        a = bg.sources(kind)
        with bg.active(kind):
            for mode in MODES:
                rows = coordinates[coordinates["mode"] == mode]
                if not len(rows):
                    continue
                z = ps.build(a, kind, mode)
                books[kind] = z.cal
                sample = ps.windows(z, early)
                for x in rows.itertuples():
                    row = tradepack.selected_rows(z.b, x.entry, x.entry + 1)[0]
                    nxt = tradepack.next_entries(
                        row, z.b.level, z.gate[x.market], x.cap
                    )
                    for i, w in enumerate(sample[: 2 if early else 4]):
                        data[x.Index, i if early else i + 2] = ps.scores(
                            nxt, z.data, *w
                        )
                print(
                    kind, mode, len(rows), round(perf_counter() - begin, 1), flush=True
                )
                del z
                gc.collect()
        del a
        gc.collect()
    require(
        books["lagged"] == books["proxy"] and np.isfinite(data).all(),
        "行情状态错位或未复算",
    )
    return data


def exit_scores(raw, ids):
    mean = np.bincount(ids, weights=raw) / np.bincount(ids)
    return 0.5 * (raw + mean[ids])


def finish():
    winners = selected()
    coordinates = winners[KEYS].drop_duplicates().reset_index(drop=True)
    markets = {}
    raw = gather(markets, coordinates)
    cols = coordinates.copy()
    cols["index"] = cols.index
    result = winners.merge(cols, on=KEYS, how="left", validate="many_to_one")
    grid = exits.grid()
    ids = pd.factorize(grid.family)[0]
    metadata = []
    for x in result.itertuples(index=False):
        w = history(x.year, x.method)
        stats = raw[x.index]
        avg = stats.mean(axis=1)
        score = float(merge(avg, w))
        robust = float(merge(avg - 0.25 * stats.std(axis=1), w))
        require(
            abs(score - x.mean) < 1.0e-9 and abs(robust - x.base) < 3.0e-7,
            "买卖方坐标数值不符",
        )
        by_sale = merge(stats, w)
        rankings = exit_scores(by_sale, ids)
        sell = int(np.argmax(rankings))
        metadata.append(
            dict(
                sell=sell,
                condition=markets["lagged"][x.market],
                gap=recipes.GAPS[x.cap],
                sale_family=grid.at[sell, "family"],
                grade_sale=rankings[sell],
                simple_sale=by_sale[sell],
                mean_error=abs(score - x.mean),
                risk_error=abs(robust - x.base),
                weights=json.dumps(w),
            )
        )
    frame = pd.concat([result, pd.DataFrame(metadata)], axis=1)
    folder = ps.directory()
    np.save(folder / "all_sales.npy", raw)
    table(folder / "coordinates.csv", coordinates)
    table(folder / "chosen.csv", frame)
    dump(
        folder / "proof.json",
        dict(
            coordinates=len(coordinates),
            sales=int(raw.size),
            mean=frame.mean_error.max(),
            risk=frame.risk_error.max(),
            hashes={
                n: digest(folder / n)
                for n in [
                    "decisions.csv",
                    "coordinates.csv",
                    "all_sales.npy",
                    "chosen.csv",
                ]
            },
        ),
    )
    print(
        "sales",
        raw.shape,
        "error",
        frame.mean_error.max(),
        frame.risk_error.max(),
        flush=True,
    )


def main():
    c = argparse.ArgumentParser()
    c.add_argument("task", choices=["pick", "sales", "both"])
    a = c.parse_args()
    init()
    if a.task in ("both", "pick"):
        pick()
    if a.task in ("both", "sales"):
        finish()


if __name__ == "__main__":
    main()

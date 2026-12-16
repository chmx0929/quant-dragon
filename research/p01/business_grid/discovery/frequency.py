"""在同机会频次坐标内比较三项综合表现，历史末日的次日开盘不参加计数。"""

import argparse
from contextlib import contextmanager
import gc
import json
from time import perf_counter
from unittest.mock import patch
import numpy as np
from numba import njit, prange
import pandas as pd
from . import (
    blend_grid as bg,
    pooled_sweep as ps,
    pooled_pick as pp,
    pooled_forward as pf,
    tradepack,
    gross,
)
from .common import init, table, dump, digest
from ..settings import require

OLD = ps.directory
METHODS = (
    "同频",
    "弱收缩",
    "强收缩",
    "去均值",
    "无平滑",
    "仅近期",
    "双时段",
    "仅实有",
    "年四次",
    "年十二次",
    "年二十四次",
    "原分收缩",
)
YEARS = (5, 2, 1, 2, 3, 4)


def path():
    return gross.DIR / "frequency"


@njit(cache=True, parallel=True)
def volume(x, level, gate, spans):
    n, m = len(x), len(gate)
    out = np.zeros((n, m, 5, len(spans)), np.int16)
    for i in prange(n):
        for t in range(x.shape[1]):
            e = x[i, t]
            if e < 0:
                continue
            for k in range(len(spans)):
                start, end = spans[k]
                if t < start or t + 1 >= end:
                    continue
                for j in range(m):
                    if gate[j, t]:
                        out[i, j, level[e], k] += 1
        for j in range(m):
            for h in range(1, 5):
                for k in range(len(spans)):
                    out[i, j, h, k] += out[i, j, h - 1, k]
    return out


def counts():
    start = perf_counter()
    rng = np.random.default_rng(115671)
    for phase in pp.KINDS:
        early = phase == "proxy"
        a = bg.sources(phase)
        with bg.active(phase):
            for mode in pp.MODES:
                loc = path() / phase / (mode + ".npy")
                loc.parent.mkdir(parents=True, exist_ok=True)
                origin = digest(ps.config(phase, mode) / "summary.json")
                if loc.with_suffix(".json").exists():
                    meta = json.loads(loc.with_suffix(".json").read_bytes())
                    require(
                        meta["source"] == origin and meta["file"] == digest(loc),
                        "旧频次统计不一致",
                    )
                    continue
                z = ps.build(a, phase, mode)
                first = ps.windows(z, early)[: 2 if early else 4]
                periods = np.array(
                    [(s, min(end + 1, len(z.gate[0]))) for s, end, _ in first], np.int32
                )
                x = tradepack.selected_rows(z.b, 0, ps.N)
                data = volume(x, z.b.level, z.gate, periods)
                checked = 0
                for _ in range(77):
                    i, m, g = [rng.integers(n) for n in (ps.N, ps.M, ps.G)]
                    for k, (begin, stop) in enumerate(periods):
                        rest = x[i, begin : stop - 1]
                        mask = (
                            (rest >= 0)
                            & z.gate[m, begin : stop - 1]
                            & (z.b.level[rest.clip(min=0)] <= g)
                        )
                        require(
                            int(mask.sum()) == int(data[i, m, g, k]),
                            "末日或开盘门槛错误",
                        )
                        checked += 1
                np.save(loc, data)
                dump(
                    loc.with_suffix(".json"),
                    dict(
                        source=origin,
                        file=digest(loc),
                        checks=checked,
                        periods=[
                            [a.p.days[a.begin + int(h)], a.p.days[a.begin + int(j) - 1]]
                            for h, j in periods
                        ],
                        peak=int(data.max()),
                    ),
                )
                print(
                    "opportunities",
                    phase,
                    mode,
                    data.shape,
                    checked,
                    round(perf_counter() - start, 1),
                    flush=True,
                )
                del z, x, data
                gc.collect()
        del a
        gc.collect()


def weights(year, method):
    require(method in METHODS, "未知历史合成")
    require(2022 <= year <= 2026, "年度越界")
    elapsed = year - 2022
    h = 0.0 if elapsed and method == "仅近期" else 1.0 / (elapsed + 1)
    prior = {1: h} if method == "仅实有" else {0: h / 2, 1: h / 2}
    if elapsed:
        prior[elapsed + 1] = 1 - h
    return {x: v for x, v in prior.items() if v > 0}


def activity(books, form):
    result = np.empty((pp.WIDTH, *pp.SHAPE), np.int16)
    for j, mode in enumerate(pp.MODES):
        for phase, columns in (("proxy", slice(0, 2)), ("lagged", slice(2, 6))):
            raw = books[phase, mode][pp.SIZE * form : pp.SIZE * (form + 1)]
            v = np.moveaxis(raw, -1, 0)
            result[columns, j] = v.reshape((len(v), *pp.SHAPE[1:]))
    return result


def within(a, n):
    diff = np.empty_like(a)
    score = np.empty_like(a)
    for i in range(len(a)):
        raw = a[i].ravel()
        num = n[i].ravel()
        bits = np.floor(np.log2(np.maximum(1, num))).astype(int) + 1
        bits[num == 0] = 0
        sizes = np.maximum(1, np.bincount(bits))
        avg = np.bincount(bits, weights=raw) / sizes
        delta = raw - avg[bits]
        sigma = np.sqrt(np.bincount(bits, weights=delta * delta) / sizes)
        diff[i] = delta.reshape(a.shape[1:])
        score[i] = (delta / np.maximum(0.05, sigma[bits])).reshape(a.shape[1:])
    return score, diff


def evidence(scores, choices, method):
    if method == "双时段" and len(choices) > 2:
        early = 0.5 * scores[0] + 0.5 * scores[1]
        late = scores[max(choices)]
        return np.minimum(early, late)
    return pp.merge(scores, choices)


def rank(data, book):
    records = []
    start = perf_counter()
    for k in range(pp.FORMS):
        raw, mean = pp.values(data, k)
        n = activity(book, k)
        require(np.all(np.abs(raw[n == 0]) < 1e-10), "空信号不应有收益或回撤")
        z, rel = within(raw, n)
        # 频次按各自可见日历单独计算。决策时不把无机会的坐标判成优胜者。
        for base, shrink, items in [
            (z, 20, ("同频", "无平滑", "仅近期", "双时段", "仅实有")),
            (z, 5, ("弱收缩",)),
            (z, 80, ("强收缩",)),
            (rel, 20, ("去均值",)),
            (raw, 0, ("年四次", "年十二次", "年二十四次")),
            (raw, 20, ("原分收缩",)),
        ]:
            con = base * n / np.maximum(n + shrink, 1)
            robust = 0.5 * (con + pp.smoothed(con))
            for method in items:
                for year in range(2022, 2027):
                    w = weights(year, method)
                    grade = evidence(con if method == "无平滑" else robust, w, method)
                    seen = np.zeros(n.shape[1:], np.int32)
                    years = 0
                    # 早段重叠只按一个起点计机会，不能把 2020—2021 加两次。
                    for t in w:
                        if t == 1 and 0 in w:
                            continue
                        seen += n[t]
                        years += YEARS[t]
                    per = {"年四次": 4, "年十二次": 12, "年二十四次": 24}.get(method, 0)
                    threshold = max(1, years * per)
                    valid = seen >= threshold
                    if not np.any(valid):
                        threshold = int(seen.max())
                        require(threshold > 0, "该形态无可观察机会")
                        valid = seen == threshold
                    grade = np.where(valid, grade, -np.inf)
                    item = pp.record(
                        grade, method, year, k, pp.merge(mean, w), pp.merge(raw, w)
                    )
                    item.update(
                        opportunities=int(seen.flat[np.argmax(grade)]),
                        minimum=threshold,
                    )
                    records.append(item)
        del raw, mean, n, z, rel, base, con, robust
        print(
            "qualified",
            k + 1,
            len(records),
            round(perf_counter() - start, 1),
            flush=True,
        )
    x = pd.DataFrame(records)
    x["order"] = (
        x.groupby(["method", "year"])
        .grade.rank(method="first", ascending=False)
        .astype(int)
    )
    return x.sort_values(["method", "year", "order"]).reset_index(drop=True)


def pick():
    source = {}
    data = {}
    book = {}
    inputs = {}
    for phase in pp.KINDS:
        for mode in pp.MODES:
            path0 = path() / phase / (mode + ".npy")
            info = json.loads(path0.with_suffix(".json").read_bytes())
            parent = digest(ps.config(phase, mode) / "summary.json")
            require(
                info["file"] == digest(path0) and info["source"] == parent,
                "频次输入变化",
            )
            data[phase, mode] = pp.inventory(phase, mode)
            book[phase, mode] = np.load(path0, mmap_mode="r")
            source[phase + "_" + mode] = parent
            inputs[phase + "_" + mode] = info["file"]
    rows = rank(data, book)
    loc = path() / "decisions.csv"
    table(loc, rows)
    dump(
        loc.with_suffix(".json"), dict(sources=source, hash=digest(loc), counts=inputs)
    )


@contextmanager
def environment():
    def config(kind, mode):
        return OLD() / kind / mode

    with (
        patch.object(ps, "config", config),
        patch.object(ps, "directory", path),
        patch.object(pp, "METHODS", METHODS),
        patch.object(pp, "history", weights),
    ):
        yield


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("steps", nargs="*", choices=("counts", "rank", "exit", "replay"))
    opt = cli.parse_args()
    init()
    for step in opt.steps or ["counts", "rank", "exit", "replay"]:
        if step == "counts":
            counts()
        elif step == "rank":
            pick()
        else:
            with environment():
                if step == "exit":
                    pp.finish()
                else:
                    pf.main()


if __name__ == "__main__":
    main()

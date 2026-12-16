"""2017—2021 年独立历史特征与同群重建。只提供可对齐的大盘和卖出条件。"""

from contextlib import contextmanager
from unittest.mock import patch
from types import SimpleNamespace
import argparse
import pickle
import json
from numba import njit
import numpy as np
import pandas as pd

from .prior_input import STORE, DIR, FIRST, LAST
from .common import init, table, digest
from . import links, lagged, earnings, factors, panel, recipes, plans
from .. import peers
from ..settings import require

ENTRIES = DIR / "entries"
ELIGIBLE = ("priority", "agree", "clear", "backed")
AVAILABLE = (
    "不限",
    "非多头",
    "多头",
    "跌停少",
    "均线上行",
    "指数回调",
    "宽度反弹",
    "宽度扩张",
    "宽度过冷",
    "领涨扩散",
    "普涨",
    "普跌",
    "温和",
    "缩量",
    "放量",
    "指数保护",
    "趋势未破",
    "新高扩散",
    "企稳",
    "高低差",
)
FULL_MARKET = recipes.markets


def restrict_market(m):
    names, gate = FULL_MARKET(m)
    index = [names.index(k) for k in AVAILABLE]
    return list(AVAILABLE), np.ascontiguousarray(gate[index])


@contextmanager
def early():
    with (
        patch.object(links, "START", FIRST),
        patch.object(links, "END", LAST),
        patch.object(links, "DIR", STORE),
        patch.object(panel, "DIR", STORE),
        patch.object(recipes, "markets", restrict_market),
        patch.object(plans, "DIR", ENTRIES),
    ):
        yield


def load():
    path = STORE / "panel.pkl"
    info = json.loads((STORE / "meta.json").read_bytes())
    require(info["sha256"] == digest(path), "早期面板哈希不匹配")
    with path.open("rb") as f:
        return pickle.load(f)


@njit(cache=True)
def companions(t, j, w, valid, raw, cols, flags, times, invalid):
    out = np.zeros((len(t), 5), np.float64)
    for i in range(len(t)):
        wave = w[i]
        if wave < 0:
            continue
        day = t[i]
        n = positive = elastic = red1 = follower = red2 = 0
        total = first = second = 0.0
        for h in range(cols.shape[1]):
            other = cols[wave, h]
            if other < 0:
                break
            if (
                other == j[i]
                or not valid[day, other]
                or invalid[day, other] >= times[wave]
            ):
                continue
            change = raw[day, other]
            n += 1
            total += change
            positive += int(change > 1e-10)
            mask = flags[wave, h]
            if mask & 4:
                elastic += 1
                red1 += int(change < -1e-10)
                first += change
            if mask & 8:
                follower += 1
                red2 += int(change < -1e-10)
                second += change
        weak = (
            elastic >= 2
            and red1 >= 0.6 * elastic
            and first <= (-0.01 + 1e-10) * elastic
        ) or (
            follower >= 2
            and red2 >= 0.6 * follower
            and second <= (-0.01 + 1e-10) * follower
        )
        strong = n >= 4 and positive >= 0.6 * n and total >= (0.01 - 1e-10) * n
        out[i, 0] = n
        out[i, 1] = total / max(n, 1) * 100
        out[i, 2] = positive / max(n, 1)
        out[i, 3] = weak
        out[i, 4] = strong
    return out


def stocks(p, waves, src, dest):
    valid = p.available & p.bounded & np.isfinite(p.ret)
    reg = peers.registry(p, waves)
    records = []
    hashes = pd.read_csv(src / "chunks.csv").set_index("first")
    for start, end in links.blocks(p):
        path = src / f"attribution_{start}.parquet"
        require(hashes.loc[start, "sha256"] == digest(path), "同群输入发生变化")
        q = pd.read_parquet(path)
        require(
            q.t.min() == start
            and q.t.max() == end - 1
            and not q.duplicated(["t", "j"]).any(),
            "股日数据不连续",
        )
        v = companions(
            q.t.to_numpy(int),
            q.j.to_numpy(int),
            q.wave.to_numpy(int),
            valid,
            p.ret,
            reg.cols,
            reg.mask,
            reg.times,
            reg.invalid,
        )
        q["ng"] = v[:, 0].astype(np.int16)
        q["group_ret"] = v[:, 1].astype(np.float32)
        q["group_up"] = v[:, 2].astype(np.float32)
        q["weak"] = v[:, 3].astype(np.int8)
        q["strong"] = v[:, 4].astype(np.int8)
        q["agree"] = ((q.k >= 0) & (q.supports > 0)).astype(np.int8)
        require((q.same <= q.ng).all(), "同概念人数超过有效同群人数")
        path = dest / f"links_{start}.parquet"
        table(path, q)
        records.append(dict(t=start, n=len(q), sha256=digest(path)))
    table(dest / "links.csv", pd.DataFrame(records))


def verify_companions():
    a = panel.assets()
    reg = peers.registry(a.p, a.waves)
    valid = a.p.available & a.p.bounded & np.isfinite(a.p.ret)
    p = a.p
    total = 0
    for t, _ in links.blocks(p):
        cols = ["ng", "group_ret", "group_up", "weak", "strong"]
        q = pd.read_parquet(
            links.DIR / f"links_{t}.parquet", columns=["t", "j", "wave", *cols]
        )
        v = companions(
            q.t.to_numpy(int),
            q.j.to_numpy(int),
            q.wave.to_numpy(int),
            valid,
            p.ret,
            reg.cols,
            reg.mask,
            reg.times,
            reg.invalid,
        )
        require(
            np.allclose(q[cols], v, atol=1e-5, rtol=1e-6, equal_nan=True),
            "复核的角色走弱或走强与原口径不同",
        )
        total += len(q)
    print("aligned", total)


def build(skip):
    p, waves = load()
    src = DIR / "membership"
    if not skip:
        prices = np.load(STORE / "concept_close.npy")
        lagged.flow(p, waves, prices, src, links.blocks(p))
    stocks(p, waves, src, STORE)
    with (
        patch.object(factors, "load_panel", lambda: (p, waves)),
        patch.object(factors.warmup, "apply", lambda _: None),
        patch.object(factors, "PRICE", STORE / "bounds.npz"),
        patch.object(factors, "DIR", STORE),
        patch.object(factors, "OUT", STORE),
        patch.object(factors, "START", FIRST),
        patch.object(factors, "END", LAST),
    ):
        factors.main()


def assets():
    p, waves = load()
    data = pd.read_parquet(earnings.DIR / "receipts.parquet", columns=["id", "ratio"])
    ratios = np.full(1 + data.id.max(), np.nan, np.float32)
    ratios[data.id] = data.ratio
    with np.load(STORE / "exclusions.npz") as src:
        risk = SimpleNamespace(all=src["all"])
    with np.load(STORE / "themes.npz") as src:
        concept = {c: src[c] for c in src.files}
    market = pd.read_csv(STORE / "market.csv", dtype={"day": str})
    require(market.day.to_list() == p.days[p.pos[FIRST] :], "早期日历不一致")
    return SimpleNamespace(
        p=p,
        waves=waves,
        risk=risk,
        market=market,
        concept=concept,
        ratios=ratios,
        begin=p.pos[FIRST],
        stop=len(p.days),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("task", choices=["check", "build", "plans"])
    cli.add_argument("--modes", nargs="+", default=ELIGIBLE, choices=ELIGIBLE)
    cli.add_argument("--skip-members", action="store_true")
    args = cli.parse_args()
    init()
    if args.task == "check":
        verify_companions()
        return
    with early():
        if args.task == "build":
            build(args.skip_members)
        else:
            a = assets()
            for mode in args.modes:
                plans.create(a, mode, "all")


if __name__ == "__main__":
    main()

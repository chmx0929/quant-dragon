"""只保留个股形态可能命中的行。同行业与同群收益均剔除个股自身。"""

import json

import numpy as np
import pandas as pd
from . import (
    gross,
    panel,
    industry_test as industry,
    links,
    flow,
    lagged,
    strict,
    factors,
)
from ..settings import OUT, require
from .common import init, dump, table, digest

PRICE = "price amount r1 r3 r5 r10 r20 mv location body up5 lower low20 ma10 before10 touch10".split()
BASE = "t j wave role age ng group_ret group_up weak strong k same rho1 rho2 clear proof same_ret same_up agree own60 own20 supports sources ranked viafit".split()
FLOW = "peers_net3 peers_big3 rho_net40 rho_big40 own_net3 own_big3".split()
NAMES = ("均线收复", "下影承接", "超跌修复", "动量加速")
INDEX = (14, 30, 259, 567)
MASK = ("buy14", "buy30", "buy259", "buy567")


def root():
    return gross.DIR / "identification"


def augment(a):
    old = np.load(OUT / "concept_close.npy")
    require(old.shape == (a.stop, 323), "概念收盘形状变化")
    industry.load(a)
    a.names = (
        pd.read_csv(OUT / "concepts.csv").sort_values("k").name.tolist()
        + a.class_names
        + ["主板等权"]
    )
    a.levels = np.column_stack([old, a.raw_levels[: a.stop], a.p.market[: a.stop]])
    require(len(a.names) == a.levels.shape[1], "行业和概念列数不符")
    a.concept = factors.concepts(a.levels)
    return a


def mask(q):
    ready = (q.price >= 3) & (q.amount >= 1) & (q.r1 < 9.8)
    main = (
        (q.price > 2)
        & (q.weak == 0)
        & (q.mv <= 800)
        & (q.amount >= 0.7)
        & (q.location > 0.55)
    )
    return np.column_stack(
        [
            ready
            & (q.before10 <= 0)
            & (q.ma10 > 0)
            & (q.r1 > 3.5)
            & (q.location > 0.42),
            ready
            & (q.lower >= 2.6)
            & (q.touch10 <= 0)
            & (q.r1 > -4.7)
            & (q.location >= 0.79),
            main & (q.body >= 0) & (q.r1 > 0) & (q.r10 - q.r1 < -8),
            main & (q.r20 > 5) & (q.r1 > 2) & (q.r3 > 0) & (q.up5 >= 2),
        ]
    )


def market(a):
    return (a.market.score.to_numpy()[:, None] >= 50) & (
        a.market["count"].to_numpy()[:, None] >= np.array([80, 80, 80, 50])
    )


def build(a):
    parts = []
    book = []
    flow_dir = flow.directory()
    inventory = pd.read_csv(flow_dir / "files.csv").set_index("first")
    labels = np.full_like(a.p.valid, -1, dtype=np.int16)
    days = market(a)
    with lagged.alternate(a):
        for start, end in links.blocks(a.p):
            frame = panel.block(a, start, columns=PRICE)
            idx = frame.t.to_numpy(), frame.j.to_numpy()
            labels[idx] = frame.k.to_numpy()
            eligible = ~a.risk.all[idx]
            section = mask(frame) & days[idx[0] - a.begin]
            possible = eligible & section.any(axis=1)
            q = frame.loc[possible, BASE + PRICE].copy()
            q[list(MASK)] = section[possible]
            t = q.t.to_numpy()
            j = q.j.to_numpy()
            sector = a.group_class[idx].astype(int)
            ind = industry.DIR / f"intersection_{start}.npy"
            require(digest(ind) == a.inventory.at[start, "sha"], "行业同伴指纹变化")
            cross = np.load(ind)[possible]
            q["sector"] = np.where(sector[possible] >= 0, sector[possible] + 323, -1)
            q["sector_peers"] = cross[:, 0].astype(int)
            q["sector_ret"] = cross[:, 3].astype(np.float32)
            q["sector_up"] = cross[:, 4].astype(np.float32)
            q["sector_gate"] = a.class_gate[t, j]
            q["deployed"] = a.deploy[t, j]
            # 行业截面使用可报价主板公司。排除股票自身，基准只对新买入股票应用额外风险门。
            r = a.p.ret[idx]
            tag = (idx[0].astype(np.int64) - start) * (len(a.class_names) + 1) + sector + 1
            own = tag[possible]
            count = np.bincount(tag)[own] - 1
            total = np.bincount(tag, weights=r)[own] - r[possible]
            green = np.bincount(tag, weights=(r > 1.0e-10))[own] - (
                r[possible] > 1.0e-10
            )
            q["industry_n"] = count
            q["industry_ret"] = (100 * total / np.maximum(1, count)).astype(np.float32)
            q["industry_up"] = (green / np.maximum(1, count)).astype(np.float32)
            q["repeat1"] = (labels[t - 1, j] == q.k.to_numpy()) & (q.k >= 0)
            for n in (5, 10):
                q["repeat" + str(n)] = sum(
                    (labels[t - ahead, j] == q.k.to_numpy()).astype(np.int16)
                    for ahead in range(1, n + 1)
                )
            data = flow_dir / f"flow_{start}.parquet"
            require(digest(data) == inventory.at[start, "sha"], "资金快照变化")
            flow0 = pd.read_parquet(data, columns=["t", "j", "k", *FLOW])
            p = q.merge(flow0, on=["t", "j", "k"], how="left", validate="one_to_one")
            require(
                np.array_equal(q[["t", "j", "k"]], p[["t", "j", "k"]]), "资金对齐变动"
            )
            parts.append(p)
            book.append(
                dict(
                    t=start,
                    end=end,
                    n=int(eligible.sum()),
                    candidates=len(q),
                    group=int(q.k.ge(0).sum()),
                    industry=int(q.sector.ge(0).sum()),
                    linked=int(q.clear.eq(1).sum()),
                    evidence=int(q.ranked.eq(1).sum()),
                )
            )
    out = pd.concat(parts, ignore_index=True)
    require(
        not out.duplicated(["t", "j"]).any() and out.t.is_monotonic_increasing,
        "候选排序异常",
    )
    eligible = out.k >= 0
    require(
        (out.loc[eligible, "same"] >= 1).all()
        and (out.loc[eligible, "age"] >= 1).all(),
        "日期或同群无效",
    )
    require(
        (out.loc[eligible, "clear"].eq(1) | out.loc[eligible, "ranked"].eq(1)).all(),
        "缺少归属来源",
    )
    path = root() / "options.parquet"
    table(path, out)
    table(root() / "coverage.csv", pd.DataFrame(book))
    meta = dict(
        candidates=len(out),
        eligible=int(eligible.sum()),
        sha=digest(path),
        concepts=int(out.loc[eligible, "k"].nunique()),
        days=a.stop - a.begin,
        source=digest(strict.ROOT / "focus/templates.csv"),
    )
    dump(root() / "coverage.json", meta)
    print(meta, flush=True)
    return out


def read(a):
    location = root() / "options.parquet"
    meta = json.loads((root() / "coverage.json").read_bytes())
    require(
        meta["sha"] == digest(location) and meta["days"] == a.stop - a.begin,
        "匹配样本变化",
    )
    return pd.read_parquet(location)


def main():
    init()
    build(augment(panel.assets()))


if __name__ == "__main__":
    main()

"""逐个收盘候选保留独立的公司和同群证据、参数特征、可成交时序。"""

from types import SimpleNamespace
from time import perf_counter
import argparse
import numpy as np
import pandas as pd
from . import (
    exits,
    factors as ft,
    lagged,
    line_verify as lv,
    links,
    manual,
    month_shuffle as ms,
    nested,
    panel,
    recipes,
    relearn as rl,
    risk_candidates as rc,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = rl.DIR / "tapes"
WIDTHS = tuple(range(5, 21))
CHANNELS = ("returns", "yesterday", "ma", "old", "volume")
MODES = ("priority", "agree", "clear", "backed")


def fields(b):
    parts = []
    with lagged.alternate(b.a):
        for index, _ in links.blocks(b.a.p):
            raw = panel.block(b.a, index)
            frame = panel.aligned(b.a, raw, "priority", None)
            proof = raw.loc[frame.index]
            for name in (
                "proof",
                "wave",
                "witness1",
                "witness2",
                "own60",
                "own20",
                "supports",
                "sources",
                "ranked",
                "viafit",
            ):
                if name in proof:
                    frame[name] = proof[name]
            frame["agreed"] = proof.agree
            frame["endorsed"] = ((frame.proof % 4) >= 2).astype(np.int8)
            parts.append(frame)
    return pd.concat(parts, ignore_index=True)


def values(x, p):
    t = x.t.to_numpy(int)
    j = x.j.to_numpy(int)
    require(t.min() > max(WIDTHS), "历史起点不足")
    prices = p.adj
    raw = lv.scaled(p.close, 100) * lv.scaled(p.factor, 10000)
    for width in WIDTHS:
        with np.errstate(divide="ignore", invalid="ignore"):
            ret = ft.ratio(prices[t, j], prices[t - width, j]).astype(np.float32)
            previous = ft.ratio(prices[t - 1, j], prices[t - width, j]).astype(
                np.float32
            )
            avg = ft.roll(prices, width)
            now = ft.ratio(prices[t, j], avg[t, j]).astype(np.float32)
            old = ft.ratio(prices[t - 1, j], avg[t - 1, j]).astype(np.float32)
            volume = (p.amount[t, j] / ft.roll(p.amount, width)[t, j]).astype(
                np.float32
            )
        for h in (now, old):
            h[np.abs(h) < 1.0e-10] = 0
        valid, before, after = lv.crossing(raw, t, j, width)
        bit = 1 << (width - 5)
        require(
            np.array_equal(
                valid & (before <= 0) & (after > 0), (x.rise.to_numpy() & bit) > 0
            ),
            "分价穿越和核对库不一致",
        )
        if width in (5, 10, 20):
            for tag, col in zip(
                ("r", "ma", "before", "vol"), (ret, now, old, volume), strict=True
            ):
                require(
                    np.allclose(
                        x[tag + str(width)].to_numpy(),
                        col,
                        atol=1e-7,
                        rtol=1e-7,
                        equal_nan=True,
                    ),
                    "滚动量价计算有误 " + str((tag, width)),
                )
        yield width, (ret, previous, now, old, volume)


def appointments(b, x, old):
    a = b.a
    p = a.p
    book = exits.arrays(a)
    require(
        np.array_equal(
            b.opening, book.settled.opening[a.begin : a.stop], equal_nan=True
        )
        and np.array_equal(b.mark, book.settled.mark[a.begin : a.stop], equal_nan=True),
        "结算基准不同",
    )
    t = x.t.to_numpy(int)
    j = x.j.to_numpy(int)
    td = np.minimum(a.stop - 1, t + 1)
    record = x[["t", "j", "theme", "wave"]].to_numpy(np.int32)
    require(
        (record >= 0).all()
        and (p.available[t, j]).all()
        and np.array_equal(t - a.begin, x.intra)
        and np.array_equal(~old[0][t, j], x.base)
        and (np.diff(t * len(p.codes) + j) > 0).all(),
        "收盘顺序或原始风险不符",
    )
    gap = book.quotes.gap[td, j]
    legal = ~a.risk.all[t, j]
    active = (t < a.stop - 1) & legal & (gap < max(recipes.GAPS))
    require(not a.risk.morning[td[active], j[active]].any(), "次日规则未生效")
    levels = np.full(len(x), len(recipes.GAPS), np.int8)
    levels[active] = np.searchsorted(recipes.GAPS, gap[active], side="right")
    regular = []
    for k, (close, pre) in enumerate(ms.eligibility(a), 1):
        require(
            np.array_equal(x["regular" + str(k)], ~(old[0] | close)[t, j]),
            "原风险约束改变",
        )
        regular.append(active & ~(old[1] | pre)[td, j])
    rng = np.random.default_rng(202612160636)
    check = np.flatnonzero(legal & (t + 1 < a.stop))
    sample = rng.choice(check, min(len(check), 5000), replace=False)
    for i in sample:
        for k, cap in enumerate(recipes.GAPS):
            require(
                bool(levels[i] <= k)
                == bool(manual.accepted(p, td[i], j[i], True, cap)),
                "晨间报价对照有异",
            )
    event = np.full(len(x), -1, np.int32)
    event[active] = np.arange(active.sum())
    data = record[active]
    return (
        data,
        book.state,
        dict(standard=legal, levels=levels, event=event, regular=np.stack(regular)),
    )


def build(early):
    stage = "past" if early else "recent"
    root = DIR / stage
    root.mkdir(exist_ok=True, parents=True)
    tic = perf_counter()
    ref = lv.DIR / stage
    with rc.base(early) as (b, rows, old):
        del rows
        a = b.a
        x = fields(b)
        original = pd.read_parquet(nested.read(ref, "stock.parquet"))
        extra = set(original.columns) - set(x.columns)
        require(
            extra
            == set(
                [
                    "base",
                    "rise",
                    "available",
                    "regular1",
                    "regular2",
                    "regular3",
                    "intra",
                    "order",
                ]
            ),
            "两份记录字段不符 " + str(sorted(extra)),
        )
        common = sorted(set(x.columns) & set(original.columns))
        require(x[common].equals(original[common]), "公司、同群或价量顺序改变")
        x = pd.concat([x, original[sorted(extra)]], axis=1)
        del original
        print(stage, len(x), len(x.columns), round(perf_counter() - tic, 2), flush=True)
        table(root / "features.parquet", x)
        table(root / "market.csv", a.market)
        for width, data in values(x, a.p):
            np.savez_compressed(
                root / f"width_{width}.npz", **dict(zip(CHANNELS, data, strict=True))
            )
            if width % 5 == 0:
                print(stage, width, round(perf_counter() - tic, 1), flush=True)
        events, cache, tags = appointments(b, x, old)
        profiles = exits.grid()
        table(root / "exits.csv", profiles)
        np.savez_compressed(
            root / "execution.npz",
            days=b.dates,
            codes=np.array(a.p.codes, dtype=str),
            opening=b.opening,
            mark=b.mark,
            market=b.tags.gates,
            **tags,
        )
        index = np.lib.format.open_memmap(
            root / "sales.npy",
            mode="w+",
            dtype=np.int16,
            shape=(len(events), len(profiles)),
        )
        base = exits.spec_array(profiles)
        for start in range(0, len(events), 30000):
            part = events[start : start + 30000]
            dates = exits.dates(part, base, cache)
            require(
                (dates >= part[:, 0, None] + 2).all() and (dates <= a.stop).all(),
                "T+1 交易约束有误",
            )
            index[start : start + len(part)] = dates - a.begin
            if start % 150000 == 0:
                print(
                    stage,
                    start + len(part),
                    len(events),
                    round(perf_counter() - tic, 1),
                    flush=True,
                )
        index.flush()
        del index
        files = [
            "features.parquet",
            "market.csv",
            "execution.npz",
            "sales.npy",
            "exits.csv",
        ] + [f"width_{width}.npz" for width in WIDTHS]
        dump(
            root / "audit.json",
            dict(
                stage=stage,
                source=digest(__file__),
                reference=digest(ref / "audit.json"),
                count=len(x),
                events=len(events),
                files={k: digest(root / k) for k in files},
            ),
        )
        print(stage, len(events), len(x), round(perf_counter() - tic, 1), flush=True)


def load(stage, columns=None):
    root = DIR / stage
    with np.load(nested.read(root, "execution.npz")) as f:
        z = SimpleNamespace(**{k: f[k] for k in f.files})
    z.sales = np.load(nested.read(root, "sales.npy"), mmap_mode="r")
    z.points = pd.read_parquet(nested.read(root, "features.parquet"), columns=columns)
    z.exits = pd.read_csv(nested.read(root, "exits.csv"))
    z.frame = pd.read_csv(nested.read(root, "market.csv"), dtype={"day": str})
    z.stage = stage
    require(
        len(z.event) == len(z.points)
        and np.array_equal(z.days, z.frame.day)
        and np.array_equal(z.market, recipes.markets(z.frame)[1]),
        "成交数据与行情错位",
    )
    return z


def width(stage, w):
    with np.load(nested.read(DIR / stage, f"width_{w}.npz")) as f:
        return SimpleNamespace(**{k: f[k] for k in CHANNELS})


def main():
    init()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stages", nargs="+", choices=rl.STAGES)
    args = parser.parse_args()
    for stage in args.stages:
        build(stage == "past")


if __name__ == "__main__":
    main()

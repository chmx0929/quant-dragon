"""逐日生成模板 3 和 6 的 5 至 20 日窗口。用完整独立候选底稿约束三个锚点。"""

import argparse
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    catalog_change as cc,
    catalog_source as cs,
    confirm_menu as cm,
    factors as ft,
    lagged,
    links,
    manual,
    month_shuffle as ms,
    nominal,
    panel,
    recipes,
    relearn as rl,
    universal_links as ul,
)
from .common import init, digest, dump, table
from ..settings import require

DIR = rl.DIR / "lookback"
WIDTHS = tuple(range(5, 21))
FOCUS = (3, 6)


def dimensions(p, width, lo, t, j):
    # 只在这两个模板的临时计算中借用形态函数读取的十日列。
    columns = {}

    def pull(name, matrix, scaled=True):
        values = matrix[t, j].astype(np.float32)
        if scaled:
            values[np.abs(values) < 1e-10] = 0.0
        columns[name] = values

    with np.errstate(invalid="ignore", divide="ignore"):
        ma = ft.roll(p.adj, width)
        gap = ft.ratio(p.adj, ma).astype(np.float32)
        pull("ma10", gap)
        pull("before10", ft.lag(gap))
        pull("touch10", ft.ratio(lo, ma))
        pull("r10", ft.ratio(p.adj, ft.lag(p.adj, width)), False)
        pull("vol10", p.amount / ft.roll(p.amount, width), False)
        pull("high10", ft.ratio(p.adj, ft.roll(p.high * p.factor, width, "max")))
    return columns


def prices(b):
    a = b.a
    subsets = []
    conditions = []
    with lagged.alternate(a):
        for t, end in links.blocks(a.p):
            raw = panel.block(a, t)
            frame = panel.aligned(a, raw, "priority")
            rows = frame.loc[b.tags.gates[33, frame.t.to_numpy() - a.begin]]
            if rows.empty:
                continue
            subsets.append(rows)
            conditions.append(
                np.column_stack(
                    [panel.basic(raw.loc[rows.index], mode) for mode in cs.MODES]
                )
            )
    points = pd.concat(subsets, ignore_index=True)
    mode = np.vstack(conditions)
    require(
        points.t.is_monotonic_increasing
        and not points.duplicated(["t", "j"]).any()
        and mode[:, 0].all(),
        "日内状态异常",
    )
    return points, mode


def verify_cases(b, z, book, columns):
    source = cs.load(cs.DIR / ("past" if b.dates[0] < "2022" else "recent"))
    values = cc.template()
    for width in (5, 10, 20):
        tmp = values.copy()
        tmp[list(FOCUS), 0] = recipes.WINDOWS.index(width)
        expect = cc.fill(b.book, tmp).iloc[columns].reset_index(drop=True)
        base = cs.plans(source, expect)
        actual = cs.plans(
            z, book.assign(entry=WIDTHS.index(width) * len(book) + book.entry)
        )
        require(
            all(
                np.array_equal(p, q) and np.array_equal(s, h)
                for (p, s), (q, h) in zip(actual, base, strict=True)
            ),
            "窗口日历或报价不同 " + str(width),
        )


def create(early):
    timer = perf_counter()
    folder = DIR / rl.STAGES[0 if early else 1]
    folder.mkdir(parents=True, exist_ok=True)
    with nominal.data(early) as b:
        rows, flags = prices(b)
        t, j = rows.t.to_numpy(int), rows.j.to_numpy(int)
        screen = ms.eligibility(b.a)
        levels = [~x[t, j] for x, _ in screen]
        p = b.a.p
        with np.load(manual.PRICE) as src:
            require(
                np.array_equal(src["days"], p.days)
                and np.array_equal(src["codes"], p.codes),
                "实际开盘数据错位",
            )
            low = src["low"] * p.factor
        selected = np.flatnonzero(b.book.template.isin(FOCUS))
        book = b.book.iloc[selected].reset_index(drop=True)
        axis = ul.axes(book)
        require((book.market == 33).all(), "选中门槛变动")
        chosen = np.full((3, len(WIDTHS), len(selected), b.size[1]), -1, np.int16)
        # 其余排序、门槛及概念条件不依赖被替换的十日列。每档仍核对一次。
        q0, g0 = recipes.filters(rows)
        r0 = recipes.ranks(rows)
        for m, w in enumerate(WIDTHS):
            vals = dimensions(p, w, low, t, j)
            x = rows.assign(**vals)
            profiles, themes = recipes.filters(x)
            ranks = recipes.ranks(x)
            require(
                np.array_equal(q0, profiles)
                and np.array_equal(g0, themes)
                and np.array_equal(r0, ranks),
                "窗口意外干预了筛选指标",
            )
            shapes = recipes.shapes(x)
            for i, accepted in enumerate(levels):
                chosen[i, m] = cm.choose(
                    t - b.a.begin,
                    j,
                    shapes,
                    profiles & accepted[:, None],
                    themes,
                    ranks,
                    b.tags.gates,
                    flags,
                    axis,
                )
            print(
                "window",
                early,
                w,
                int((chosen[1, m] >= 0).sum()),
                round(perf_counter() - timer, 2),
                flush=True,
            )
        # 这里按所有模式直接选择已排序的序列，实际取用时只读该模板的原有模式。
        matrix = chosen.reshape(3, 1, len(WIDTHS) * len(book), b.size[1])
        pool = cs.offers(b, matrix, screen, folder)
        # 展开成只读别名，避免为不同归属复制成交时间。
        pool.picks = np.broadcast_to(
            matrix, (3, len(cs.MODES), matrix.shape[2], b.size[1])
        )
        book["entry"] = np.arange(len(book))
        verify_cases(b, pool, book, selected)
        tapes = []
        sales = []
        for m in range(len(WIDTHS)):
            bundle = cs.plans(pool, book.assign(entry=m * len(book) + book.entry))
            tapes.append(np.stack([q for q, s in bundle]))
            sales.append(np.stack([s for q, s in bundle]))
        np.savez_compressed(
            folder / "series.npz",
            days=b.dates,
            selected=selected,
            widths=WIDTHS,
            picks=np.stack(tapes),
            sold=np.stack(sales),
        )
        table(
            folder / "positions.csv",
            b.book.iloc[selected].reset_index().rename(columns={"index": "slot"}),
        )
        dump(
            folder / "audit.json",
            dict(
                days=len(b.dates),
                early=early,
                verified=[5, 10, 20],
                candidates=len(rows),
                source=digest(__file__),
                files={
                    file: digest(folder / file)
                    for file in [
                        "series.npz",
                        "positions.csv",
                        "events.npz",
                        "exits.csv",
                        "sales.npy",
                    ]
                },
            ),
        )
        print(
            "verified",
            len(rows),
            len(selected),
            round(perf_counter() - timer, 2),
            flush=True,
        )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=rl.STAGES)
    args = cli.parse_args()
    init()
    create(args.stage == "past")


if __name__ == "__main__":
    main()

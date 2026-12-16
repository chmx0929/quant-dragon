"""把窗口和市场条件拆开，生成任意当晚市场状态均可独立拦截的逐日名单。"""

import argparse
from time import perf_counter
from types import SimpleNamespace

import numpy as np
import pandas as pd

from . import (
    catalog_change as cc,
    catalog_source as cs,
    confirm_menu as cm,
    lagged,
    links,
    lookback_source as lk,
    manual,
    month_shuffle as ms,
    nested,
    nominal,
    panel,
    recipes,
    relearn as rl,
    universal_links as ul,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = rl.DIR / "joint_state"
WIDTHS = lk.WIDTHS


def rows(b):
    subsets = []
    options = []
    with lagged.alternate(b.a):
        for t, _ in links.blocks(b.a.p):
            raw = panel.block(b.a, t)
            frame = panel.aligned(b.a, raw, "priority")
            use = raw.loc[frame.index]
            require(
                (use.proof >= 0).all() and np.array_equal(use.k, frame.theme),
                "归属为空或引用了另一条概念",
            )
            options.append(np.column_stack([panel.basic(use, k) for k in cs.MODES]))
            subsets.append(frame)
    points = pd.concat(subsets, ignore_index=True)
    choices = np.vstack(options)
    t = points.t.to_numpy(int)
    j = points.j.to_numpy(int)
    require(
        np.array_equal(choices[:, 0], np.ones(len(points), bool))
        and (np.diff(t.astype(np.int64) * len(b.a.p.codes) + j) > 0).all()
        and np.array_equal(b.tags.theme[t, j], points.theme),
        "顺序、归属或口径错误",
    )
    return points, choices


def validate(b, region, pick, sold, columns):
    ref = cs.load(cs.DIR / region)
    base = cc.template()
    ref.market = ref.market.copy()
    market = ref.market[33].copy()
    ref.market[33] = True
    for w in (5, 10, 20):
        new = base.copy()
        new[[3, 6], 0] = recipes.WINDOWS.index(w)
        spec = cc.fill(b.book, new).iloc[columns].reset_index(drop=True)
        plans = cs.plans(ref, spec)
        u = WIDTHS.index(w)
        for f, (p, s) in enumerate(plans):
            require(
                np.array_equal(pick[u, f], p) and np.array_equal(sold[u, f], s),
                "无大盘门的日序列不符",
            )
    with np.load(nested.read(lk.DIR / region, "series.npz")) as f:
        require(
            np.array_equal(f["days"], b.dates)
            and np.array_equal(columns, f["selected"])
            and np.array_equal(f["widths"], WIDTHS),
            "单独窗口维度有误",
        )
        for name, all_series in (("picks", pick), ("sold", sold)):
            require(
                np.array_equal(f[name], np.where(market, all_series, -1)),
                "单独窗口未复现",
            )


def create(early):
    tic = perf_counter()
    region = rl.STAGES[0 if early else 1]
    folder = DIR / "source" / region
    folder.mkdir(parents=True, exist_ok=True)
    with nominal.data(early) as b:
        x, modes = rows(b)
        t = x.t.to_numpy(int)
        j = x.j.to_numpy(int)
        dates = t - b.a.begin
        flags = ms.eligibility(b.a)
        permitted = [~k[t, j] for k, _ in flags]
        p = b.a.p
        with np.load(manual.PRICE) as f:
            require(
                np.array_equal(f["days"], p.days)
                and np.array_equal(f["codes"], p.codes),
                "价格与证券不对应",
            )
            low = f["low"] * p.factor
        columns = np.flatnonzero(b.book.template.isin(lk.FOCUS))
        book = b.book.iloc[columns].reset_index(drop=True)
        require(len(book) == 144 and book.market.eq(33).all(), "模板编号有变")
        rules = ul.axes(book)
        market = b.tags.gates.copy()
        market[33] = True
        matrix = np.empty((3, len(WIDTHS), len(book), b.size[1]), np.int16)
        profile, gates = recipes.filters(x)
        ranks = recipes.ranks(x)
        for i, width in enumerate(WIDTHS):
            vals = lk.dimensions(p, width, low, t, j)
            data = x.assign(**vals)
            forms = recipes.shapes(data)
            for h, good in enumerate(permitted):
                matrix[h, i] = cm.choose(
                    dates,
                    j,
                    forms,
                    profile & good[:, None],
                    gates,
                    ranks,
                    market,
                    modes,
                    rules,
                )
            print(
                width,
                len(x),
                int((matrix[1, i] >= 0).sum()),
                round(perf_counter() - tic, 2),
                flush=True,
            )
            del data, forms
        matrix = matrix.reshape(3, 1, -1, b.size[1])
        pool = cs.offers(b, matrix, flags, folder)
        pool.picks = np.broadcast_to(
            matrix, (3, len(cs.MODES), matrix.shape[2], b.size[1])
        )
        pool.market = market
        book["entry"] = np.arange(len(book))
        picks = []
        sold = []
        for i, width in enumerate(WIDTHS):
            result = cs.plans(pool, book.assign(entry=i * len(book) + book.entry))
            picks.append(np.stack([k for k, _ in result]))
            sold.append(np.stack([v for _, v in result]))
        picks = np.stack(picks)
        sold = np.stack(sold)
        validate(b, region, picks, sold, columns)
        np.savez_compressed(
            folder / "series.npz",
            picks=picks,
            sold=sold,
            widths=WIDTHS,
            days=b.dates,
            columns=columns,
            codes=np.array(p.codes, dtype=str),
        )
        table(folder / "rules.csv", b.book.iloc[columns].reset_index())
        table(folder / "market.csv", b.a.market[["day", "score", "count"]])
        dump(
            folder / "audit.json",
            dict(
                region=region,
                candidates=len(x),
                widths=len(WIDTHS),
                rules=len(book),
                validated=True,
                files={
                    k: digest(folder / k)
                    for k in (
                        "rules.csv",
                        "market.csv",
                        "series.npz",
                        "events.npz",
                        "sales.npy",
                        "exits.csv",
                    )
                },
                script=digest(__file__),
            ),
        )
        print(region, len(x), round(perf_counter() - tic, 1), flush=True)


def load(early):
    region = rl.STAGES[0 if early else 1]
    folder = DIR / "source" / region
    with np.load(nested.read(folder, "series.npz")) as f:
        z = SimpleNamespace(**{k: f[k] for k in f.files})
    z.report = pd.read_csv(nested.read(folder, "market.csv"), dtype={"day": str})
    z.rules = pd.read_csv(nested.read(folder, "rules.csv"))
    require(
        np.array_equal(z.report.day, z.days)
        and np.array_equal(z.columns, z.rules["index"])
        and np.array_equal(z.widths, WIDTHS),
        "输入日期或模板对应错误",
    )
    return z


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--early", action="store_true")
    arg = cli.parse_args()
    init()
    create(arg.early)


if __name__ == "__main__":
    main()

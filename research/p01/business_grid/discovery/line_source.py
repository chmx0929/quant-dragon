"""均线穿越事件的原始成交和收盘证据。收盘候选与次日价格分开保存。"""

from time import perf_counter
from types import SimpleNamespace
import numpy as np
import pandas as pd
from . import (
    exits,
    joint_input as ji,
    line_verify as lv,
    manual,
    month_shuffle as ms,
    nested,
    recipes,
    risk_candidates as rc,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = lv.DIR / "events"


def source(early):
    stage = "past" if early else "recent"
    stock = lv.DIR / stage
    target = DIR / stage
    target.mkdir(parents=True, exist_ok=True)
    x = pd.read_parquet(nested.read(stock, "stock.parquet"))
    x = x[x.rise.ne(0) & x.r1.gt(0)].reset_index(drop=True)
    start = perf_counter()
    with rc.base(early) as (b, rows, old):
        a = b.a
        p = a.p
        with np.load(nested.read(stock, "shape.npz")) as f:
            require(
                np.array_equal(f["codes"], p.codes)
                and np.array_equal(f["days"], p.days)
                and int(f["start"]) == a.begin
                and np.array_equal(f["market"], b.tags.gates),
                "收盘日期或证券错位",
            )
        book = exits.arrays(a)
        require(
            np.array_equal(
                b.opening, book.settled.opening[a.begin : a.stop], equal_nan=True
            )
            and np.array_equal(
                b.mark, book.settled.mark[a.begin : a.stop], equal_nan=True
            ),
            "价格与换股不匹配",
        )
        t = x.t.to_numpy(int)
        j = x.j.to_numpy(int)
        records = x[["t", "j", "theme", "wave"]].to_numpy(np.int32)
        require(
            np.all(records >= 0)
            and np.array_equal(t - a.begin, x.intra)
            and np.all(p.available[t, j])
            and np.array_equal(~old[0][t, j], x.base),
            "股票池或归属变动",
        )
        f = ms.eligibility(a)
        before = ~a.risk.all[t, j]
        day = np.minimum(a.stop - 1, t + 1)
        gap = book.quotes.gap[day, j]
        valid = (t < a.stop - 1) & (gap < max(recipes.GAPS)) & before
        require(not a.risk.morning[day[valid], j[valid]].any(), "受限股票进入事件表")
        combined = np.ones((3, len(x)), bool)
        for i, (u, v) in enumerate(f):
            require(
                np.array_equal(x["regular" + str(i + 1)], ~(old[0] | u)[t, j]),
                "盘后风险口径错误",
            )
            combined[i] = (~(old[1] | v)[day, j]) & valid
        # 完整股票档的 risk.all 只留下原有非解禁限制，所有用于交易的口径另加解禁与案件。
        weights = np.where(
            valid, np.searchsorted(recipes.GAPS, gap, side="right"), len(recipes.GAPS)
        ).astype(np.int8)
        rng = np.random.default_rng(202612160617)
        for i in rng.choice(len(x), min(3500, len(x)), replace=False):
            if not before[i] or day[i] == t[i]:
                continue
            for k, cap in enumerate(recipes.GAPS):
                require(
                    bool(weights[i] <= k)
                    == bool(manual.accepted(p, day[i], j[i], True, cap)),
                    "开盘价格分位未通过独立核对",
                )
        ev = records[valid]
        print(stage, len(x), len(ev), round(perf_counter() - start, 2), flush=True)
        variants = exits.grid()
        last = exits.dates(ev, exits.spec_array(variants), book.state)
        require(
            (last > ev[:, 0, None] + 1).all() and (last <= a.stop).all(),
            "出现 T+0 或穿过截止日",
        )
        release = (last - a.begin).astype(np.int16)
        key = np.full(len(x), -1, np.int32)
        key[valid] = np.arange(len(ev))
        q = x.copy()
        q["standard"] = before
        table(target / "rows.parquet", q)
        table(target / "exits.csv", variants)
        table(target / "market.csv", a.market)
        np.save(target / "sales.npy", release)
        np.savez_compressed(
            target / "execution.npz",
            days=b.dates,
            codes=np.array(p.codes, dtype=str),
            opening=b.opening,
            mark=b.mark,
            levels=weights,
            event=key,
            regular=combined,
            market=b.tags.gates,
        )
        names = [
            "rows.parquet",
            "exits.csv",
            "market.csv",
            "sales.npy",
            "execution.npz",
        ]
        dump(
            target / "audit.json",
            dict(
                count=len(x),
                accepted=len(ev),
                source=digest(__file__),
                stock=digest(stock / "audit.json"),
                files={k: digest(target / k) for k in names},
            ),
        )
        print(
            stage,
            len(release),
            int((weights == 0).sum()),
            round(perf_counter() - start, 2),
            flush=True,
        )


def load(stage):
    root = DIR / stage
    z = SimpleNamespace()
    with np.load(nested.read(root, "execution.npz")) as f:
        for name in f.files:
            setattr(z, name, f[name])
    z.sales = np.load(nested.read(root, "sales.npy"), mmap_mode="r")
    z.exits = pd.read_csv(nested.read(root, "exits.csv"))
    z.points = pd.read_parquet(nested.read(root, "rows.parquet"))
    z.frame = pd.read_csv(nested.read(root, "market.csv"), dtype={"day": str})
    require(
        np.array_equal(z.days, z.frame.day)
        and np.array_equal(z.market, recipes.markets(z.frame)[1]),
        "市场对齐错误",
    )
    z.stage = stage
    z.ref = ji.load(stage == "past")
    return z


def main():
    init()
    for early in (True, False):
        source(early)


if __name__ == "__main__":
    main()

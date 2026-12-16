"""将固定均线收复在每个市场门和开盘要求下的可成交路径编码。"""

import argparse
from types import SimpleNamespace
from time import perf_counter
import numpy as np
import pandas as pd
from . import (
    market_grid as mg,
    shape_source as ss,
    nested,
    early_settlement as es,
    line_source as ls,
    line_menu as lm,
    recipes,
    relearn as rl,
)
from .common import init, table, digest, dump
from ..settings import require

DIR = ls.lv.DIR / "cross"


def markets(frame):
    names, values = recipes.markets(frame)
    rows = [dict(study="market", name=key, hot=-1, limit=-1, delay=0) for key in names]
    flags = list(values)
    for kind, hot, count, lag, mask in mg.masks(
        frame.score.to_numpy(), frame["count"].to_numpy()
    ):
        rows.append(dict(study=kind, name=kind, hot=hot, limit=count, delay=lag))
        flags.append(mask)
    return pd.DataFrame(rows).rename_axis("market").reset_index(), np.stack(flags)


def take(stage, risk):
    tic = perf_counter()
    z = ls.load(stage)
    root = DIR / "index" / str(risk) / stage
    root.mkdir(parents=True, exist_ok=True)
    grid = lm.windows()
    raw = lm.proposals(z, lm.original(z, risk), grid)
    market, flags = markets(z.frame)
    require(np.array_equal(flags[:37], z.market), "大盘指标有异")
    selected = (raw >= 0) & z.regular[risk - 1, raw]
    require((z.event[raw[selected]] >= 0).all(), "无效开仓")
    rows, inv = np.unique(raw[selected], return_inverse=True)
    rec = np.full(raw.shape, -1, np.int32)
    rec[selected] = inv.reshape(-1)
    levels = np.where(selected, z.levels[raw], 100)
    data = z.points.iloc[rows]
    codes = data.j.to_numpy(np.int32)
    when = data.intra.to_numpy(np.int32)
    sales = z.sales[z.event[rows]]
    require(
        np.array_equal(
            data.t.to_numpy() - data.intra.to_numpy(),
            np.full(len(data), int(data.t.iat[0] - when[0])),
        )
        and (when[:, None] + 2 <= sales).all(),
        "交易时点无效",
    )
    print(
        stage,
        risk,
        len(rows),
        rec.shape,
        flags.shape,
        round(perf_counter() - tic, 1),
        flush=True,
    )
    mapping, start, pos = ss.market_paths(rec, levels, flags)
    require((np.diff(start) >= 0).all() and start[-1] == len(pos), "路径指针不一致")
    np.savez_compressed(
        root / "index.npz",
        when=when,
        codes=codes,
        sales=sales,
        start=start,
        rows=rows,
        mapping=mapping,
        days=z.days,
    )
    np.save(root / "positions.npy", pos)
    table(root / "markets.csv", market)
    table(root / "entries.csv", grid)
    files = ["index.npz", "positions.npy", "markets.csv", "entries.csv"]
    used = len(start) - 1
    dump(
        root / "audit.json",
        dict(
            method=digest(__file__),
            risk=risk,
            events=len(rows),
            paths=used,
            raw=mapping.size,
            samples=mapping.size * 419,
            needed=used * 419 * 20,
            files={k: digest(root / k) for k in files},
        ),
    )
    print(
        stage,
        risk,
        mapping.size,
        used,
        len(pos),
        round(used * 419 * 20 / 2**30, 4),
        round(perf_counter() - tic, 1),
        flush=True,
    )


def load(stage, risk):
    root = DIR / "index" / str(risk) / stage
    with np.load(nested.read(root, "index.npz")) as f:
        z = SimpleNamespace(**{k: f[k] for k in f.files})
    z.pos = np.load(nested.read(root, "positions.npy"), mmap_mode="r")
    with np.load(nested.read(ls.DIR / stage, "execution.npz")) as f:
        require(np.array_equal(z.days, f["days"]), "行情日历不符")
        z.opening, z.mark = f["opening"], f["mark"]
        codes = f["codes"]
    with np.load(nested.read(es.DIR / stage, "update.npz")) as f:
        require(
            np.array_equal(codes, f["codes"]) and np.array_equal(z.days, f["days"]),
            "结算日历变化",
        )
        z.zero = f["zero"]
    z.root = root
    return z


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--risk", nargs="+", type=int, choices=(1, 2, 3), default=[2])
    a = cli.parse_args()
    init()
    for risk in a.risk:
        for stage in rl.STAGES:
            take(stage, risk)


if __name__ == "__main__":
    main()

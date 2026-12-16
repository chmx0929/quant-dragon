"""买方逐日首选。市场、价格限制与账户状态另算，未进池证券不能在任何分支递补。"""

import argparse
import numpy as np
import pandas as pd
from time import perf_counter
from . import panel, links, recipes
from .common import ROOT, init, table, dump, digest
from ..settings import require

DIR = ROOT / "entries"


def create(a, mode, scope):
    root = DIR / scope / mode
    root.mkdir(exist_ok=True, parents=True)
    params = recipes.coordinates()
    table(root / "rules.csv", params)
    market, mask = recipes.markets(a.market)
    table(
        root / "markets.csv",
        pd.DataFrame(dict(market=market, sessions=mask.sum(axis=1))),
    )
    tic = perf_counter()
    readout = np.full((len(params), a.stop - a.begin), -1, np.int16)
    attribution = np.full((a.stop, len(a.p.codes)), -1, np.int16)
    groups = attribution.copy()
    quality = np.zeros_like(attribution, dtype=np.uint8)
    count = 0
    verified = 0
    ns = 0
    for t, end in links.blocks(a.p):
        frame = panel.block(a, t)
        z = panel.aligned(a, frame, mode, scope)
        require(
            z.t.is_monotonic_increasing and not z.duplicated(["t", "j"]).any(),
            "信号日重复",
        )
        day = z.t.to_numpy(int)
        col = z.j.to_numpy(int)
        require(not getattr(a.risk, scope)[day, col].any(), "风险股进入候选")
        require(np.all((np.diff(day) > 0) | (np.diff(col) > 0)), "同日候选未按代码升序")
        attribution[day, col] = z.theme.to_numpy(np.int16)
        groups[day, col] = frame.loc[z.index, "wave"].to_numpy(np.int16)
        quality[day, col] = (
            z.verified + 2 * z.clear + 4 * z.strong + 8 * z.weak
        ).to_numpy(np.uint8)
        gates = recipes.shapes(z)
        profiles, themes = recipes.filters(z)
        ranks = recipes.ranks(z)
        require(np.isfinite(ranks).all(), "排序存在缺失")
        block = recipes.select(day, col, gates, profiles, themes, ranks, t, end)
        require(block.shape == (len(params), end - t), "交易规则坐标数不同")
        readout[:, t - a.begin : end - a.begin] = block
        # 独立用布尔筛选复算每段有、无信号的同日排序。
        rng = np.random.default_rng(t)
        for i, d in zip(
            rng.integers(len(params), size=60),
            rng.integers(t, end, size=60),
            strict=True,
        ):
            pos = int(i)
            sel = pos % len(recipes.SORT)
            pos //= len(recipes.SORT)
            gate = pos % len(recipes.THEMES)
            pos //= len(recipes.THEMES)
            profile = pos % len(recipes.QUALITY)
            form = pos // len(recipes.QUALITY)
            valid = (day == d) & gates[:, form] & profiles[:, profile] & themes[:, gate]
            best = col[valid][ranks[valid, sel].argmax()] if valid.any() else -1
            require(best == block[i, d - t], "日首选检查失败")
            verified += 1
            ns += int(best >= 0)
        count += len(z)
        print(mode, scope, t, len(z), round(perf_counter() - tic, 1), flush=True)
    require((readout >= -1).all(), "负索引错误")
    temp = root / "selected.tmp"
    with temp.open("wb") as fp:
        np.save(fp, readout)
    temp.replace(root / "selected.npy")
    np.savez_compressed(
        root / "tags.npz", theme=attribution, wave=groups, quality=quality
    )
    dump(
        root / "status.json",
        dict(
            mode=mode,
            pool=scope,
            days=a.stop - a.begin,
            n=count,
            recipes=len(params),
            markets=len(market),
            gaps=len(recipes.GAPS),
            active=int((readout >= 0).sum()),
            checked=verified,
            signals=ns,
            sha256=digest(root / "selected.npy"),
            tags=digest(root / "tags.npz"),
            seconds=perf_counter() - tic,
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument(
        "--pool",
        default="all",
        choices=("all", "repaired", "pool", "conservative", "repaired_pct"),
    )
    cli.add_argument(
        "--modes",
        nargs="+",
        default=["priority", "dynamic", "agree", "group"],
        choices=panel.MODES,
    )
    opt = cli.parse_args()
    init()
    a = panel.assets()
    for mode in opt.modes:
        create(a, mode, opt.pool)


if __name__ == "__main__":
    main()

"""改变概念关联证据，复算 576 种底层策略的历史、9 种组合和各年空仓重启。"""

from time import perf_counter
from unittest.mock import patch
from contextlib import contextmanager
import argparse
import json
import gc
import numpy as np
import pandas as pd
from . import (
    allocations,
    bank,
    blend_grid as bg,
    confirm_menu as cm,
    continuity as ct,
    continuity_variants as cv,
    lagged,
    period_bank as pb,
    regime as rg,
    regime_review as rr,
    regime_variants as rv,
    specific_rules as sr,
    universal_links as ul,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = sr.DIR.parent / "backtest"


def library(folder):
    rec = json.loads((folder / "audit.json").read_bytes())
    path = folder / "mapping.npz"
    require(rec["files"][path.name] == digest(path), "映射发生更改")
    with np.load(path) as src:
        return src["names"], src["rows"]


def evaluate(b, now, past, positions, previous, current, meta, ix, label, dest):
    standard, active, ranks, settings = cv.plan(b, past, now)
    simple, daily, orders = cv.simulation(b, standard, active, settings, ix, label)
    source = (*current[:3], positions, b.opening, b.mark)
    config = meta[0].loc[list(rv.KEYS)]
    order, flag, rank = rv.reselect(source, previous, now, past, config, b.book)
    require(np.array_equal(flag, active), "各组胜率门不一致")
    with patch.object(cv, "NAMES", rv.NAMES):
        special, track, trades = cv.simulation(b, order, flag, config, ix, label)
    if ix == 0:
        with np.load(ct.DIR / "recent/schedule.npz") as f:
            require(
                np.array_equal(standard, f["order"][settings.group])
                and np.array_equal(active, f["enabled"][4]),
                "普通名单不符",
            )
        require(
            np.array_equal(order, meta[1][config.group])
            and np.array_equal(active, meta[2][4]),
            "条件名单不符",
        )
        for actual, original, keys, names in (
            (
                simple,
                pd.read_parquet(ct.DIR / "recent/scores.parquet"),
                cv.KEYS,
                cv.NAMES,
            ),
            (special, meta[4], rv.KEYS, rv.NAMES),
        ):
            ref = original.set_index(["id", "begin"])
            for row in actual.itertuples():
                item = ref.loc[(keys[names.index(row.algo)], row.begin)]
                require(
                    np.allclose(
                        [getattr(row, v) for v in bank.DAILY],
                        item[bank.DAILY].to_numpy(float),
                        atol=1e-10,
                        rtol=1e-10,
                    ),
                    "收益或回撤不符",
                )
    joint = pd.concat([simple, special], ignore_index=True)
    for name, x in (
        ("summary.csv", joint),
        ("daily.parquet", pd.concat([daily, track], ignore_index=True)),
        ("orders.parquet", pd.concat([orders, trades], ignore_index=True)),
        ("members.csv", pd.concat([ranks, rank], ignore_index=True)),
    ):
        table(dest / name, x)
    np.savez_compressed(
        dest / "series.npz",
        picks=np.stack([k[0] for k in positions]),
        sold=np.stack([k[1] for k in positions]),
        order=np.concatenate([standard, order]),
        active=active,
        names=np.asarray(cv.NAMES + rv.NAMES),
    )
    return joint


@contextmanager
def prepared(b, labels, exclusions, origin):
    series = [None] * 3
    positions = [None] * 3
    for stage in (1, 3, 2):
        close, opened = exclusions[stage]
        with cm.reassign(b, labels, close, opened) as child:
            positions[stage - 1] = (child.picks, child.sold)
            series[stage - 1] = allocations.series(child)
            if origin is not None:
                require(
                    all(
                        np.array_equal(x, y)
                        for x, y in zip(
                            origin[stage - 1], positions[stage - 1], strict=True
                        )
                    ),
                    "底层拟单受影响",
                )
            if stage == 2:
                yield child, series, positions


def run(folder, destination, limit):
    tick = perf_counter()
    previous = rg.historical(True)
    current = rg.historical(False)
    meta = rr.params()
    names, maps = library(folder)
    inputs = digest(folder / "audit.json")
    q = ul.get()
    (z,) = ul.read(q, False)
    with bg.active("lagged"):
        b = bank.restore("technical")
        a = b.a
        past = [pb.observations(True, i) for i in (1, 2, 3)]
        exclusions = {i: pb.exclusion(b, i)[1] for i in (1, 2, 3)}
        result = []
        with lagged.alternate(a):
            for ix, label in enumerate(names[: limit or None]):
                dest = destination / str(ix)
                target = dest / "completed.json"
                if target.is_file():
                    status = json.loads(target.read_bytes())
                    require(
                        status["source"] == inputs
                        and status["label"] == label
                        and all(
                            digest(dest / name) == v
                            for name, v in status["files"].items()
                        ),
                        "已完成的对照来源不一致",
                    )
                    summary = pd.read_csv(dest / "summary.csv")
                else:
                    labels, changed = cm.maplabels(q, z, maps[ix])
                    with prepared(
                        b, labels, exclusions, current[3] if not ix else None
                    ) as (core, series, positions):
                        summary = evaluate(
                            core,
                            series,
                            past,
                            positions,
                            previous,
                            current,
                            meta,
                            ix,
                            str(label),
                            dest,
                        )
                    dump(
                        target,
                        dict(
                            label=str(label),
                            source=inputs,
                            retained=len(labels),
                            changed=changed,
                            files={
                                key: digest(dest / key)
                                for key in (
                                    "summary.csv",
                                    "series.npz",
                                    "daily.parquet",
                                    "orders.parquet",
                                    "members.csv",
                                )
                            },
                        ),
                    )
                    del labels, series, positions, core
                    gc.collect()
                result.append(summary)
                print(
                    ix, label, len(summary), round(perf_counter() - tick, 1), flush=True
                )
    total = pd.concat(result, ignore_index=True)
    table(destination / "comparison.csv", total)
    dump(
        destination / "audit.json",
        dict(
            total=len(total),
            done=len(result),
            sha=digest(destination / "comparison.csv"),
            source=inputs,
        ),
    )


def main():
    init()
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=0)
    run(sr.DIR, DIR, p.parse_args().limit)


if __name__ == "__main__":
    main()

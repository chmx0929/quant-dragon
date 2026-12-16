"""2017—2021 年完整观察池与 2022 年之后的独立锚点。"""

from contextlib import contextmanager, nullcontext
from unittest.mock import patch
from time import perf_counter
import argparse
import json

import numpy as np
import pandas as pd

from . import (
    allocations,
    bank,
    blend_grid as bg,
    enriched,
    guarded,
    lagged,
    menu_cases as mc,
    rank_slots as slots,
)
from .common import init, table, dump, digest
from ..settings import require

ROOT = guarded.DIR / "previous"


@contextmanager
def past():
    with (
        bg.active("proxy"),
        patch.object(mc, "candidate_root", lambda: ROOT / "catalog"),
        patch.object(lagged, "alternate", lambda a: nullcontext()),
    ):
        b = bank.restore("early_menu")
        spec = pd.read_csv(slots.source("catalog") / "spec.csv")
        require(spec.equals(b.book), "前后期规则不能按下标直接比较")
        yield b


def exclusion(b, stage):
    return next(
        z for i, z in enumerate(enriched.exclusions(b.a, "verified")) if i == stage
    )


def prepare(build_source):
    tic = perf_counter()
    with past() as b:
        if build_source:
            mc.single(b)
        q = mc.rows(b)
        evidence = enriched.folder("verified") / "past" / "signals.npz"
        for i, (name, (close, opened)) in enumerate(
            enriched.exclusions(b.a, "verified")
        ):
            if not i:
                continue
            picks = mc.route(b, q, close)
            with np.load(evidence) as planned:
                require(
                    np.array_equal(planned["p" + str(i)], picks[list(enriched.KEYS)]),
                    "早期风险重排差异",
                )
            with mc.rebuilt(b, picks, close, opened) as cur:
                nav, count, wins = allocations.series(cur)
                checks = []
                for key in range(len(cur.book)):
                    history, orders = cur.recheck(np.full(cur.size[1], key, np.int32))
                    require(
                        np.array_equal(history.sells.cumsum(), count[key]),
                        "平仓时点不同",
                    )
                    require(
                        np.allclose(history.nav, nav[key], rtol=1e-10, atol=1e-10),
                        "复投复算失败",
                    )
                    checks.append(len(orders))
                path = ROOT / str(i)
                path.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(
                    path / "series.npz",
                    picks=picks,
                    sold=cur.sold,
                    nav=nav,
                    count=count,
                    wins=wins,
                    dates=cur.dates,
                )
                table(
                    path / "summary.csv",
                    bank.summarize((nav, count, wins)).assign(
                        expert=range(len(nav)), orders=checks
                    ),
                )
                meta = dict(
                    label=name,
                    periods=cur.size[1],
                    checks=len(checks),
                    orders=sum(checks),
                    hashes={s: digest(path / s) for s in ("series.npz", "summary.csv")},
                )
                dump(path / "audit.json", meta)
                print(
                    i,
                    meta["checks"],
                    meta["orders"],
                    round(perf_counter() - tic, 2),
                    flush=True,
                )


def observations(early, stage):
    path = ROOT / str(stage) if early else slots.source("verified/" + str(stage))
    file = "series.npz" if early else "calendar.npz"
    record = json.loads((path / "audit.json").read_bytes())
    require(
        digest(path / file) == record["hashes" if early else "files"][file],
        "观察记录已修改",
    )
    with np.load(path / file) as x:
        return tuple(x[c] for c in ("nav", "count", "wins"))


@contextmanager
def assets(early, stage=2):
    if early:
        with past() as b:
            close, opened = exclusion(b, stage)[1]
            cached = observations(True, stage)
            with np.load(ROOT / str(stage) / "series.npz") as inp:
                picks, sold = inp["picks"], inp["sold"]
            with mc.rebuilt(b, picks, close, opened) as cur:
                require(np.array_equal(cur.sold, sold), "前期卖点差异")
                require(
                    all(
                        np.array_equal(x, y)
                        for x, y in zip(cached, allocations.series(cur))
                    ),
                    "前期观察轨迹差异",
                )
                yield cur
    else:
        with slots.assets("verified/" + str(stage)) as cur:
            require(
                all(
                    np.array_equal(x, y)
                    for x, y in zip(observations(False, stage), allocations.series(cur))
                ),
                "后期观察轨迹差异",
            )
            yield cur


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("--catalog", action="store_true")
    opt = cli.parse_args()
    prepare(opt.catalog)


if __name__ == "__main__":
    main()

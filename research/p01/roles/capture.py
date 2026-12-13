"""提取同一 P01 日线规则下的宽突破候选和真实的逐日卖点布尔值。无联网或在线接口。"""

from __future__ import annotations

import argparse
import contextlib
from collections import defaultdict
import math
import os
import shlex
import sys
from unittest.mock import patch

import pandas as pd

from config import v7
from research.rebuild import p01_timing, topdown_v9
from research.concept_roles.rotation import p01_tape
from research.concept_roles.rotation.common import (
    END,
    OUT,
    TRAIN,
    SCREEN,
    ROOT,
    digest,
    panel,
    read,
    save,
)

DEST = OUT / "interaction"
NAMES = (
    "stock_dump",
    "stock_break_ma5",
    "stock_lost_bull_5_10_20",
    "sector_lost_bull_5_20_60",
)
LENGTH = 12
DELAYS = (0, 1, 2)


def original_args(until):
    if os.getenv("ENTRY_MODE", "open") != "open":
        raise ValueError("只测开盘成交")
    return shlex.split(v7.as_command(p01_timing.CACHE, "UNUSED", until))[1:]


def collect(p, until):
    """把突破日涨幅下界由 6 降至 3，保存所有合格票，随后在完整候选上应用各实验。"""
    args = original_args(until)
    args[args.index("--pct-b") + 1] = "3.0"
    lots = p01_tape.Lots()
    with (
        patch.object(sys, "argv", args),
        patch.object(topdown_v9, "DailyPriceBounds", p01_tape.local_bounds(p)),
    ):
        if topdown_v9.main(candidate_study=lots) != 0:
            raise RuntimeError("候选内核异常")
    result = lots.result
    for row in result["signals"]:
        if not math.isfinite(row["sector_ret5"]):
            row["sector_ret5"] = None
    base = read(OUT / f"lots_standard_{END}.json")
    hi = [r for r in result["signals"] if r["pct"] > 6]
    if hi != [r for r in base["signals"] if r["buy_day"] <= until]:
        raise ValueError("放宽涨幅条件后不能精确复现原候选和排序")
    result.update(
        params=v7.params_snapshot()["sha256"],
        end=until,
        args=args,
        kernel=digest(ROOT / args[0]),
    )
    save(DEST / f"wide_{until}.json", result)
    print("wide", until, len(result["signals"]), "standard", len(hi), flush=True)


def all_signals(until):
    paths = [
        DEST / f"wide_{until}.json",
        *(OUT / f"lots_{m}_{END}.json" for m in ("no_concept", "market")),
    ]
    return [s for file in paths for s in read(file)["signals"] if s["buy_day"] <= until]


class Flags:
    """只收录每票每日原判定。即使早已触发卖点，也继续记录反事实持有的卖点，直到最长观察期。"""

    reuses_entries = True

    def __init__(self, p, until):
        self.book = defaultdict(dict)
        for s in all_signals(until):
            j = p.pos[s["buy_day"]]
            for skip in DELAYS:
                if j + skip >= len(p.days):
                    continue
                d = p.days[j + skip]
                self.book[d][s["code"]] = dict(
                    code=s["code"],
                    sector=s["sector"],
                    type="B",
                    rr=0.0,
                    brk=None,
                    conc_n=0,
                )
        self.flags = {}
        self.original = topdown_v9._TrendExit((5, 10, 20), (5, 20, 60), False)
        self.done = False

    def opening_orders(self, day):
        self.day = day
        return self.book[day].values()

    def decide(self, i, code, sector, close, industry, hits, market, hold):
        below = self.original.decide(
            i, code, sector, close, industry, hits, market, False
        )
        if set(below) - set(NAMES) or market:
            raise ValueError(f"出现计划外卖点 {below}")
        mask = sum(1 << NAMES.index(k) for k in set(below))
        row = (self.day, code, mask, bool(hold))
        key = (self.day, code)
        if self.flags.setdefault(key, row) != row:
            raise ValueError(f"卖点不应受入场时间影响 {key}")
        return []

    @staticmethod
    def close_at_horizon(closes, entry, hold):
        return ["end_probe"] if len(closes) >= LENGTH else []

    @staticmethod
    def reason(hits):
        return "探针到期"

    def finish(self, trades, open_positions, missing, industry_meta):
        if missing:
            raise ValueError("独立轨迹有缺少官方边界的报价")
        self.done = True


def collect_exits(p, until):
    args = original_args(until)
    flags = Flags(p, until)
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(sys, "argv", args))
        stack.enter_context(
            patch.object(topdown_v9, "DailyPriceBounds", p01_tape.local_bounds(p))
        )
        rc = topdown_v9.main(
            candidate_study=flags,
            exit_study=flags,
            holding_rules=flags.close_at_horizon,
        )
    if rc or not flags.done:
        raise ValueError("P01 卖点提取失败")
    frame = pd.DataFrame(
        list(flags.flags.values()), columns=["day", "code", "mask", "hold"]
    )
    dest = DEST / f"flags_{until}.parquet"
    frame.to_parquet(dest, index=False)
    save(
        DEST / f"flags_{until}.json",
        dict(
            names=NAMES,
            n=len(frame),
            end=until,
            sha256=digest(dest),
            candidates=digest(DEST / f"wide_{until}.json"),
            kernel=digest(ROOT / args[0]),
            params=v7.params_snapshot()["sha256"],
            length=LENGTH,
        ),
    )
    print("daily exits", until, len(frame), frame.hold.sum(), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("entries", "exits"))
    cli.add_argument("--until", choices=(TRAIN, SCREEN, END), default=END)
    opts = cli.parse_args()
    pp = panel(opts.until)
    (collect if opts.action == "entries" else collect_exits)(pp, opts.until)

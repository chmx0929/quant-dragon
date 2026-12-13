"""用 P01 原内核逐日枚举所有候选的独立委托。仅在单独进程内替换只读输入适配器。

撮合结果另存，原排序完成后才允许查结果。账户回放时逐日恢复空仓和在途约束。
market 组用当时主板等权曲线替代所有行业，关闭概念和行业趋势门，保留低点涨幅条件。
"""

from __future__ import annotations

import argparse
import contextlib
import math
import os
import shlex
import sys
from unittest.mock import patch

import numpy as np

from config import v7
from research.rebuild import p01_timing, topdown_v9, v7_fine_panel, v7_frontier

from .common import END, OUT, PRICE_HASH, ROOT, SCREEN, TRAIN, digest, panel, save

TAPES = ("standard", "no_concept", "market")


def local_bounds(p):
    """直接读取有指纹的原价涨跌停、开盘停牌，不触发内核缺档时的远程补数。"""

    class HistoricalBounds:
        def __init__(self, start, end):
            self.missing = set()

        def quote(self, code, day, quote, time="09:30"):
            if time != "09:30":
                raise ValueError("仅开盘撮合")
            i, j = p.pos[day], p.col[code]
            if not quote or p.halted[i, j]:
                return None
            if not p.bounded[i, j]:
                self.missing.add((day, code))
                return None
            return dict(
                quote, up_limit=float(p.ceiling[i, j]), down_limit=float(p.floor[i, j])
            )

    return HistoricalBounds


def market_panel(p):
    class MarketPanel:
        def __init__(
            self, source, days, codes, etf, close, pct, amount, board_ok, **kw
        ):
            group = "主板等权"
            index = [p.pos[d] for d in days]
            level = p.market[index]
            self.codes = np.array([c for c in codes if c in p.col])
            self.sectors = {group: self.codes.tolist()}
            self.industry = {group: group}
            self.active = {group: np.ones(len(days), bool)}
            self.quotes = {
                group: dict(
                    dates=days,
                    close=level,
                    pct=np.r_[0, 100 * (level[1:] / level[:-1] - 1)],
                    amount=np.nansum(np.where(p.available, p.amount * 1000, 0), axis=1)[
                        index
                    ],
                )
            }

        def members(self, sector, i):
            return self.codes

        def sector_at(self, i, j):
            return "主板等权"

    return MarketPanel


class Lots(v7_frontier.CandidateStudy):
    def __init__(self):
        super().__init__("base")
        self.result = None

    def record(self, day, buy_day, code, sector, rank, **inputs):
        super().record(day, buy_day, code, sector, rank, **inputs)
        self.rows[-1].update(sector=sector, bull=int(inputs["bull_count"]))
        if not all(map(math.isfinite, rank)):
            raise ValueError("P01 排序缺值")

    def finish(self, trades, open_positions, missing, industry_meta):
        if missing:
            raise ValueError(f"模拟委托缺少官方边界 {len(missing)}")
        self.result = dict(
            signals=self.rows,
            closed=trades,
            held=open_positions,
            etf_sha=industry_meta["sha256"],
        )


def collect(mode="standard", until=END):
    if mode not in TAPES or os.environ.get("ENTRY_MODE", "open") != "open":
        raise ValueError("非标准运行环境")
    p = panel(until)
    args = shlex.split(v7.as_command(p01_timing.CACHE, "UNUSED", until))[1:]
    if mode != "standard":
        args[args.index("--concept-mode") + 1] = "0"
    if mode == "market":
        args[args.index("--align-mode") + 1] = "0"
        for key in ("--entry-sector-ma-nonbear", "--exit-sector-trend-ma"):
            args[args.index(key) + 1] = ""
        args.extend(["--sector-above-off", "1", "--sector-updown-off", "1"])
    # 不改变正式入口和业务数据。只在单线程离线提取阶段局部替换，退出即还原。
    lots = Lots()
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(sys, "argv", args))
        stack.enter_context(
            patch.object(topdown_v9, "DailyPriceBounds", local_bounds(p))
        )
        if mode == "market":
            stack.enter_context(
                patch.object(v7_fine_panel, "FinePanel", market_panel(p))
            )
        if topdown_v9.main(candidate_study=lots) != 0 or lots.result is None:
            raise RuntimeError("P01 候选提取失败")
    res = lots.result
    res.update(
        mode=mode,
        until=until,
        args=args,
        prices=PRICE_HASH,
        cache=digest(ROOT / p01_timing.CACHE),
        kernel=digest(ROOT / args[0]),
        params=v7.params_snapshot()["sha256"],
    )
    for row in res["signals"]:
        if not math.isfinite(row["sector_ret5"]):
            row["sector_ret5"] = None
        if p.pos[row["buy_day"]] != p.pos[row["day"]] + 1:
            raise ValueError("次日委托错位")
    save(OUT / f"lots_{mode}_{until}.json", res)
    print(
        mode, until, {k: len(res[k]) for k in ("signals", "closed", "held")}, flush=True
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=TAPES)
    cli.add_argument("--until", choices=(TRAIN, SCREEN, END), default=END)
    opts = cli.parse_args()
    collect(opts.mode, opts.until)

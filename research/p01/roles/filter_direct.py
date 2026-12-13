"""单遍运行原 P01 内核核对避弱原排序（0/4/19），收盘过滤不依赖候选缓存。"""

from __future__ import annotations

import argparse
from unittest.mock import patch
import numpy as np

from research.concept_roles.rotation.common import (
    COST,
    END,
    POOLS,
    TRAIN,
    panel,
    read,
    save,
    window,
)
from research.rebuild import topdown_v9
from . import condition_direct, conditioned, direct, frontier, group, portfolio, study

OUT = conditioned.FOLDER / "direct_filter"


def main(source, until, original=False):
    study.check_lock()
    folder = conditioned.FOLDER / "direct_original" if original else OUT
    low = 6.0 if original else 5.5
    p = panel(until)
    decision = direct.Decision(p, source)
    seen = set()
    excluded = set()

    class Aligned(topdown_v9._AlignEntry):
        """保留原 P01 个股与行业筛选，并将同群弱放在比较排序之前。"""

        def __call__(self, i, code, sector, closes, industry, **kw):
            if not super().__call__(i, code, sector, closes, industry, **kw):
                return False
            day = str(p.days[i + len(p.days) - len(closes)])
            seen.add((day, code))
            if condition_direct.check_signal(decision, {"day": day, "code": code})[1]:
                excluded.add((day, code))
                return False
            return True

    # 内核每次读取的均线、收盘角色与原价上限来自同一份面板。原流程退出时还原。
    with (
        patch.object(direct, "FOLDER", folder),
        patch.object(direct, "panel", return_value=p),
        patch.object(topdown_v9, "_AlignEntry", Aligned),
    ):
        direct.run(source, low, until, original=original)
        if not seen:
            raise ValueError("原内核未经过过滤入口")
        assets = portfolio.make_inputs(p, until)
        x = portfolio.setup(p, assets, group.registry(p, source), "standard")
        if not original:
            x = conditioned.overlay(x, assets)
        ledger = portfolio.single(x, (0, 4, 19), *window(p, end=until))
        if any(
            (o.signal, o.code) not in seen - excluded
            for o in ledger.orders.itertuples()
        ):
            raise ValueError("内核入场候选与实测排序不同")
        info = frontier.check_direct(ledger, p, source, low, until)
        records = read(folder / (info["file"] + ".json"))["trades"]
        returns = np.asarray([q["exit_px"] / q["entry_px"] for q in records])
        net = returns * (1 - COST) - 1
        expected = ledger.metrics("test")
        if (
            len(net) != expected["closed"]
            or int((net > 1.0e-10).sum()) != expected["wins"]
        ):
            raise ValueError("重新扣费后盈利笔数不一致")
        info.update(
            seen=len(seen),
            excluded=len(excluded),
            gross_wins=int((returns > 1).sum()),
            net_wins=int(expected["wins"]),
            net_win=expected["win"],
            net_total=expected["total"],
            drawdown=expected["dd"],
        )
        save(folder / (info["file"] + "_checked.json"), info)
        print(
            info["file"], info["closed"], info["net_win"], info["max_error"], "verified"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=POOLS)
    parser.add_argument("--until", choices=[END, TRAIN], default=END)
    parser.add_argument(
        "--original", action="store_true", help="保留原 P01 涨幅和开盘条件"
    )
    cli = parser.parse_args()
    main(cli.source, cli.until, cli.original)

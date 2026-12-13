"""原 P01 内核独立核对 12/4/19。先重取各日全部合格股，只用信号日信息分组。

内核第二遍保留原均线过滤和同档排序。退出独立从原价面板和原始群组重新枚举。
不读取已实现的盈亏决定计划。实际成交对账只在完整回放结束后进行。
"""

from __future__ import annotations

from collections import defaultdict
import argparse
import sys
from unittest.mock import patch
import numpy as np
import pandas as pd
from research.rebuild import topdown_v9
from research.concept_roles.rotation import p01_tape
from research.concept_roles.rotation.common import (
    END,
    TRAIN,
    POOLS,
    panel,
    read,
    save,
    window,
)
from . import conditioned, condition_report, direct, frontier, group, portfolio, study
from .capture import original_args

OUT = conditioned.FOLDER / "direct"


def check_signal(decision, row):
    """独立核算四人成组、六成上涨、均涨 1%，以及任一跟随组走弱的判断。"""
    p = decision.p
    t, j = p.pos[row["day"]], p.col[row["code"]]
    relation = decision.link(t, j)
    if not relation:
        return False, False
    _, when, k = relation
    all_moves, flex, small = [], [], []
    for c in decision.members[k]:
        if (
            c == j
            or not p.available[t, c]
            or not p.bounded[t, c]
            or not np.isfinite(p.ret[t, c])
            or not p.suitable[when : t + 1, c].all()
        ):
            continue
        rate = p.ret[t, c]
        all_moves.append(rate)
        mask = decision.mask.get((k, c), 0)
        if mask & 4:
            flex.append(rate)
        if mask & 8:
            small.append(rate)
    strong = (
        len(all_moves) >= 4
        and sum(r > 1e-10 for r in all_moves) / len(all_moves) >= 0.6
        and np.mean(all_moves) >= 0.01 - 1.0e-10
    )
    weak = any(
        len(g) >= 2
        and sum(r < -1e-10 for r in g) / len(g) >= 0.6
        and np.mean(g) <= -0.01 + 1e-10
        for g in (flex, small)
    )
    return bool(strong), bool(weak)


def tier(decision, rows):
    """一旦同日有未被剔除的强组候选，只在该档比较原排序。无则保留其它可选者。"""
    available = defaultdict(set)
    first = defaultdict(set)
    for row in rows:
        day, code = row["day"], row["code"]
        strong, weak = check_signal(decision, row)
        if weak:
            continue
        available[day].add(code)
        if strong:
            first[day].add(code)
    return {d: first.get(d, v) for d, v in available.items()}


def main(source, until):
    study.check_lock()
    OUT.mkdir(exist_ok=True)
    p = panel(until)
    args = original_args(until)
    path = OUT / direct.label(source, 5.5, until)
    for name, v in (
        ("--pct-b", 5.5),
        ("--pct-max", 9.5),
        ("--abort-open-gap", 3.0),
        ("--out", path.with_suffix(".json").as_posix()),
    ):
        args[args.index(name) + 1] = str(v)
    lots = p01_tape.Lots()
    with (
        patch.object(sys, "argv", args),
        patch.object(topdown_v9, "DailyPriceBounds", p01_tape.local_bounds(p)),
    ):
        if topdown_v9.main(candidate_study=lots):
            raise ValueError("提取原候选失败")
    decision = direct.Decision(p, source)
    allowed = tier(decision, lots.result["signals"])

    class Aligned(topdown_v9._AlignEntry):
        def __call__(self, i, code, sector, closes, industry, **kw):
            if not super().__call__(i, code, sector, closes, industry, **kw):
                return False
            day = p.days[i + len(p.days) - len(closes)]
            return code in allowed.get(day, ())

    class LocalBounds(p01_tape.local_bounds(p)):
        def __init__(self, start, end):
            super().__init__(start, end)
            self.official = 0
            self.halted = set()

        def quote(self, code, day, quote, time="09:30"):
            result = super().quote(code, day, quote, time)
            if result is not None:
                self.official += 1
            if p.halted[p.pos[day], p.col[code]]:
                self.halted.add((day, code))
            return result

    with (
        patch.object(sys, "argv", args),
        patch.object(topdown_v9, "_AlignEntry", Aligned),
        patch.object(topdown_v9, "DailyPriceBounds", LocalBounds),
    ):
        if topdown_v9.main(exit_study=decision, holding_rules=decision):
            raise ValueError("独立账户运行失败")
    pd.DataFrame(decision.observations).to_csv(
        path.with_suffix(".csv"), index=False, encoding="utf-8-sig"
    )
    assets = portfolio.make_inputs(p, until)
    x = conditioned.overlay(
        portfolio.setup(p, assets, group.registry(p, source), "standard"), assets
    )
    ledger = portfolio.single(x, (12, 4, 19), *window(p, end=until))
    daily = condition_report.ordering(x, 12, 4, x.obs.flags[:, 0])
    original = {(r["day"], r["code"]) for r in lots.result["signals"]}
    tested = {
        (p.days[t], p.codes[j])
        for (t, j), rate in zip(x.ids, x.pct, strict=True)
        if 5.5 < rate <= 9.5
    }
    if tested != original:
        raise ValueError(f"内核合格股不同 {list(tested ^ original)[:3]}")
    for i, offers in enumerate(daily):
        head = p.codes[offers[0][1]] if offers else None
        if (head is not None and head not in allowed.get(p.days[i], set())) or (
            head is None and p.days[i] in allowed
        ):
            raise ValueError("入选档次错误")
    with patch.object(direct, "FOLDER", OUT):
        info = frontier.check_direct(ledger, p, source, 5.5, until)
    info.update(candidates=len(original), days_passed=len(allowed), args=args)
    info["raw_closed"] = read(path.with_suffix(".json"))["n"]
    save(OUT / (path.name + "_checked.json"), info)
    print(info["file"], info["closed"], info["max_error"], "verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=POOLS)
    parser.add_argument("--until", choices=[END, TRAIN], default=END)
    cli = parser.parse_args()
    main(cli.source, cli.until)

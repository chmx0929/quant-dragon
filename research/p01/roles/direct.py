"""绕开网格账户，在原 P01 的候选和持仓循环中直接复验探索组合。输出限于研究目录。"""

from __future__ import annotations

from collections import defaultdict
from unittest.mock import patch
import argparse
import sys

import numpy as np
import pandas as pd

from research.rebuild import topdown_v9
from research.concept_roles.rotation import p01_tape, pools
from research.concept_roles.rotation.common import END, TRAIN, POOLS, panel, read, save
from .capture import DEST, original_args

FOLDER = DEST / "direct"


class Decision:
    """只使用当日已知的成员和当日可观测同行，独立于批量实现。"""

    slug = "follow_through"

    def __init__(self, p, source):
        self.p = p
        self.profile = dict(
            source=source,
            period=120,
            mean_threshold=-0.01,
            decline_share=0.6,
            size=2,
            age=4,
            trail=0.05,
        )
        self.hold_rule = topdown_v9._HoldingRules(5.0, 3)
        w, r = pools.load(p, source)
        self.mask = {(int(v.wave), int(v.j)): int(v.mask) for v in r.itertuples()}
        self.members = w.members.tolist()
        self.by_stock = defaultdict(list)
        for wave in w.itertuples():
            for j in wave.members:
                self.by_stock[int(j)].append((int(wave.confirm_idx), int(wave.wave)))
        self.observations = []

    def decide(self, i, code, sector, close, industry, hits, market, hold):
        self.day = i + len(self.p.days) - len(close)
        if not 0 <= self.day < len(self.p.days):
            raise ValueError("内核日历不符")
        self.j = self.p.col[code]
        if market:
            raise ValueError("市场卖点应关闭")
        return []

    def link(self, t, own):
        best = None
        for when, k in reversed(self.by_stock[own]):
            if when < t - 120:
                break
            if when >= t or not self.p.suitable[when : t + 1, own].all():
                continue
            mask = self.mask.get((k, own), 0)
            score = (bool(mask), when, mask.bit_count(), -k)
            if best is None or score > best[0]:
                best = (score, when, k)
        return best

    def __call__(self, closes, entry, hold):
        p = self.p
        d = self.day
        j = self.j
        t = d - len(closes)
        event = self.link(t, j)
        values = [[], []]
        changes = []
        if event:
            _, when, k = event
            for c in self.members[k]:
                if (
                    j == c
                    or not (p.available[d, c] and p.bounded[d, c])
                    or not np.isfinite(p.ret[d, c])
                    or not p.suitable[when : d + 1, c].all()
                ):
                    continue
                for index, role in enumerate((4, 8)):
                    if self.mask.get((k, c), 0) & role:
                        values[index].append(float(p.ret[d, c]))
        for v in values:
            changes.append(
                len(v) >= 2
                and 5 * sum(a < -1e-10 for a in v) >= 3 * len(v)
                and np.mean(v) <= -0.01 + 1e-10
            )
        old = self.hold_rule(closes, entry, hold)
        out = old or (["follow"] if any(changes) else [])
        self.observations.append(
            dict(
                day=str(p.days[d]),
                code=str(p.codes[j]),
                signal=str(p.days[t]),
                wave=event[2] if event else -1,
                confirmed=str(p.days[event[1]]) if event else "",
                flex_n=len(values[0]),
                followers_n=len(values[1]),
                flex_down=sum(a < -1e-10 for a in values[0]),
                followers_down=sum(a < -1e-10 for a in values[1]),
                flex_avg=np.mean(values[0]) if values[0] else None,
                followers_avg=np.mean(values[1]) if values[1] else None,
                flex_weak=changes[0],
                followers_weak=changes[1],
                hold=bool(hold),
                reason="|".join(out),
            )
        )
        return out

    @staticmethod
    def reason(hits):
        return hits[0]


def label(source, low, until):
    return f"{source}_{int(low * 100)}_{until}"


def run(source, low, until, *, original=False):
    p = panel(until)
    FOLDER.mkdir(exist_ok=True)
    path = FOLDER / label(source, low, until)
    args = original_args(until)
    args[args.index("--out") + 1] = path.with_suffix(".json").as_posix()
    if original:
        if FOLDER == DEST / "direct" or low != float(args[args.index("--pct-b") + 1]):
            raise ValueError("原价格条件的复核必须与限涨版本分开保存")
    else:
        for key, value in [
            ("--pct-b", low),
            ("--pct-max", 9.5),
            ("--abort-open-gap", 3.0),
        ]:
            args[args.index(key) + 1] = str(value)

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

    sell = Decision(p, source)
    with (
        patch.object(sys, "argv", args),
        patch.object(topdown_v9, "DailyPriceBounds", LocalBounds),
    ):
        if topdown_v9.main(exit_study=sell, holding_rules=sell):
            raise ValueError("内核运行失败")
    frame = pd.DataFrame(sell.observations)
    frame.to_csv(path.with_suffix(".csv"), index=False, encoding="utf-8-sig")
    doc = read(path.with_suffix(".json"))
    save(
        FOLDER / (path.name + "_meta.json"),
        dict(
            args=args, observations=len(frame), trade_count=doc["n"], independent=True
        ),
    )
    print(path.name, doc["n"], len(frame), flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", choices=POOLS)
    cli.add_argument("--low", type=float, choices=(5.5, 6.0), default=5.5)
    cli.add_argument("--until", choices=(TRAIN, END), default=END)
    a = cli.parse_args()
    run(a.source, a.low, a.until)

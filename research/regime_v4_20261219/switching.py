"""每年首个收盘前选择规则。历史试算账户绝不转入真实或被测账户。"""

from __future__ import annotations
from itertools import product
import numpy as np
from .families import shrink, pulse, overheat, runup, active, new_entry
from .development import js, load, evaluate, save_screen, CUTOFF, score
from .refine import spec
from .cross import StockBook
from .engine import grid


def variations():
    return {
        "vol": [
            shrink(),
            shrink(0.875),
            shrink(0.925),
            shrink(0.9, 4),
            shrink(0.9, 3, 25),
        ],
        "pulse": [
            pulse(),
            pulse(5),
            pulse(15),
            pulse(10, 5),
            pulse(10, 7),
            pulse(10, 6, 5),
        ],
        "liquid": [
            active(),
            active(cut=0.4),
            active(cut=0.6),
            active(win=180),
            active(15),
        ],
        "board": [
            overheat(op="thin"),
            overheat(5, 10, "thin"),
            overheat(5, 14, "thin"),
            overheat(3, 12, "thin"),
            overheat(10, 12, "thin"),
        ],
        "price": [runup(), runup(15), runup(25), runup(20, "cut")],
        "extra": [
            new_entry(),
            new_entry(11, 1.1),
            new_entry(11, 1.2),
            new_entry(width=0.2),
            new_entry(width=0.3),
        ],
    }


def rolling(b):
    """估值只用相同历史窗口内的独立账户。所有时段右端点严格小于下一年首日。"""
    x = b.x
    bank = variations()
    names = list(bank)
    group = np.array(["v4"] + [label for label, rows in bank.items() for _ in rows])
    plans = np.stack(
        [b.base] + [b.plan(spec(rule)) for label in names for rule in bank[label]]
    )
    yrs = np.unique(x.days // 10000)
    logs = []
    for i, y in enumerate(yrs):
        stop = int(x.days.searchsorted(y * 10000 + 101))
        if stop < 700:
            continue
        starts = np.unique([max(0, stop - 242 * k) for k in (3, 5)])
        ends = np.full(len(starts), stop)
        assert x.days[stop - 1] < y * 10000 + 101
        # 主估值与日线不利估值都要有效。后者不依赖历史竞价证据是否随年代变化。
        stats = grid(
            x.days[:stop],
            x.bars,
            plans[:, :stop].copy(),
            starts,
            ends,
            np.array([0, 5]),
        )
        assert np.isfinite(stats).all() and np.all(stats[..., 0] > 0)
        delta = score(stats, ends - starts)
        delta = delta - delta[0]
        for name in names:
            subset = delta[group == name]
            center = subset[0]
            smooth = np.median(subset, axis=0)
            value = float(
                min(np.mean(center, axis=0).min(), np.mean(smooth, axis=0).min())
            )
            logs.append(
                dict(
                    year=int(y),
                    last_day=int(x.days[stop - 1]),
                    group=name,
                    value=value,
                    weak=float(np.minimum(center, smooth).min()),
                )
            )
    return logs


def selected(records, year, min_gain=0.01, strict=False, scope=0):
    eligible = {
        row["group"]: row["value"]
        for row in records
        if row["year"] == year
        and row["value"] > min_gain
        and (not strict or row["weak"] > 0)
    }
    included = []
    if scope == 2 and "extra" in eligible:
        included.append("extra")
    if "vol" in eligible:
        included.append("vol")
    if scope >= 1 and "board" in eligible:
        included.append("board")
    if scope == 1 and "price" in eligible:
        included.append("price")
    sell = max(["pulse", "liquid"], key=lambda k: eligible.get(k, -np.inf))
    if sell in eligible:
        included.append(sell)
    return included


class LabBook(StockBook):
    def __init__(self, x):
        super().__init__(x)
        self.runs = None
        self.cached = {}

    def schedule(self, params):
        if self.runs is None:
            self.runs = rolling(self)
        return {
            int(y): selected(self.runs, y, **params)
            for y in np.unique(self.x.days // 10000)
        }

    def plan(self, s):
        if "switch" not in s:
            return super().plan(s)
        assert list(s) == ["switch"]
        bank = variations()
        result = self.base.copy()
        for y, active_rules in self.schedule(s["switch"]).items():
            active_key = tuple(active_rules)
            if active_key not in self.cached:
                self.cached[active_key] = super().plan(
                    spec(*[bank[k][0] for k in active_rules])
                )
            mask = self.x.days // 10000 == y
            result[mask] = self.cached[active_key][mask]
        return result


def screen():
    b = LabBook(load().section(20170101, CUTOFF))
    specs = [{}] + [
        {"switch": dict(min_gain=a, strict=c, scope=k)}
        for a, c, k in product((0, 0.01, 0.02, 0.03), (False, True), (0, 1, 2))
    ]
    stats, sz = evaluate(b, specs)
    d = save_screen("annual", specs, stats, sz)
    for i in d.nlargest(4, "dev").index:
        print(
            i,
            js(specs[i]),
            b.schedule(specs[i]["switch"]) if i else "v4",
            np.round(d.iloc[i][["dev", "nav", "dd", "dnav", "ddd"]].to_numpy(float), 3),
        )


if __name__ == "__main__":
    screen()

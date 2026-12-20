"""开发期组合。每项改动单独保留，便于拆分和检验相邻参数。"""

from __future__ import annotations
from itertools import product, combinations
import numpy as np
from .cross import StockBook
from .refine import rule, spec, joint
from .development import evaluate, save_screen, CUTOFF, load, js


def pulse(delta=10, wait=6, lag=3):
    c = (
        [f"chg_score{lag}", delta / 100, 1]
        if lag
        else joint(*[[f"chg_score{n}", delta / 100, 1] for n in (3, 5, 7)], need=2)
    )
    return rule("hold", [6, wait], c, "b")


def shrink(level=0.9, short=3, long=20, op="skip", unit="amt"):
    c = [f"{unit}_ratio{short}_{long}", level, -1]
    return rule(op, 0 if op == "skip" else 0.25, c, "a")


def overheat(n=5, ceiling=12, op="skip"):
    return rule(
        op,
        0 if op == "skip" else 0.5 if op == "thin" else 0.25,
        [f"board{n}", ceiling, 1],
    )


def runup(bound=20, op="skip"):
    return rule(op, 0 if op == "skip" else 0.25, ["pick_gain20", bound, 1], "b")


def new_entry(idx=11, level=1.15, width=0.25, key="amt_ratio5_60"):
    return rule("secondary", idx, joint([key, level, 1], ["wide1", width, -1]))


def active(n=20, win=240, cut=0.5, hold=6):
    return rule("hold", [8, hold], [f"unit_pct{n}_{win}", cut, 1])


def catalog():
    # 在同一侧只允许一个持有期。新增策略在原门关闭时才有机会参与。
    return {
        "extra": [new_entry(i, c) for i, c in product((9, 11), (1.1, 1.15, 1.2))]
        + [new_entry(11, 1.1, key="vol10_1")],
        "vol": [
            shrink(z, n, 20, op)
            for n, z, op in product((3, 5), (0.875, 0.9, 0.925), ("skip", "cut"))
        ],
        "board": [
            overheat(5, h, op) for h, op in product((10, 12, 14), ("skip", "thin"))
        ]
        + [
            rule("cut", 0.25, ["high_ratio1_60", 1.05, 1]),
            rule("cut", 0.25, ["rel_board3_240", 0.75, 1]),
        ],
        "price": [runup(z, op) for z, op in product((15, 20, 25), ("skip", "cut"))],
        "exit": [pulse(z, t, n) for z, t, n in product((10, 20), (6, 7), (3, 5, 0))]
        + [active(20, w, c) for w, c in product((180, 240), (0.4, 0.5, 0.6))]
        + [rule("hold", [8, 6], ["brok10", z, -1]) for z in (20, 25, 30)]
        + [
            rule("hold", [8, 6], ["recent_earn_12", 0.05, 1]),
            rule("hold", [8, 6], ["idx_pct120", 0.4, 1]),
        ],
        "budget": [rule("memory", n) for n in (6, 8, 10)],
    }


def pairwise():
    groups = catalog()
    for k in (1, 2, 3):
        for labels in combinations(groups, k):
            # 不在额外买点上套用原首名条件、原分支的监督信号。
            if "extra" in labels and "price" in labels:
                continue
            for pack in product(*[groups[key] for key in labels]):
                if "extra" in labels and "recent_earn" in js(pack):
                    continue
                yield "+".join(labels), spec(*pack)


def screen():
    b = StockBook(load().section(20170101, CUTOFF))
    families, specs = zip(("base", {}), *pairwise())
    print(len(specs), "组合", len(set(map(js, specs))), flush=True)
    stats, sz = evaluate(b, specs)
    d = save_screen("pairs", specs, stats, sz)
    # 三条组合的上下行不代表相邻参数，不从行号推断邻域。
    d["set"] = families
    top = d[d.eligible & (d.positive >= 2)].sort_values("dev", ascending=False)
    print("通过", len(top), flush=True)
    for r in top.groupby("set", sort=False).head(1).head(6).itertuples():
        print(r.i, js(specs[r.i]), np.round([r.dev, r.nav, r.dd, r.dnav, r.ddd], 3))
    print(top.groupby("set", sort=False).size().head(6))


if __name__ == "__main__":
    screen()

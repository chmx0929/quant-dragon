"""分开检验市场阶段、近期强势股延续、额外买点和邻近窗口。不访问留出收益。"""

from __future__ import annotations
from itertools import product
import numpy as np
import pandas as pd
from .development import evaluate, load, save_screen, CUTOFF, js
from .policies import Book


class ResearchBook(Book):
    def __init__(self, x):
        super().__init__(x)
        m = x.frame
        self.new = {}

        def post(k, v, limits=()):
            self.values[k] = v.to_numpy(float)
            if limits:
                self.new[k] = limits

        for n in (1, 2, 3, 4, 5, 7, 10, 15, 20):
            post("chg_score" + str(n), (m.score - m.score.shift(n)) / 100)
            for k, a, limits in [
                ("height", m.m_height, (2, 3, 4, 5, 6, 7, 8)),
                (
                    "pairs",
                    100 * m.m_multi / m.m_count,
                    (0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4, 0.5),
                ),
                ("hits", 100 * m.m_hits / m.m_count, (0.3, 0.5, 0.7, 1, 1.25, 1.5, 2)),
                (
                    "seal",
                    m.m_hits / (m.m_hits + m.m_broken).replace(0, np.nan),
                    (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8),
                ),
                ("follow", m.follow, (-0.75, -0.5, -0.25, 0, 0.25, 0.5, 0.75, 1.0)),
                ("prem", m.premium, (-1, -0.5, 0, 0.5, 1.0, 1.5, 2.0)),
                ("med", m["median"], (-0.5, -0.25, 0, 0.25, 0.5)),
                (
                    "concentration",
                    m.concentration,
                    (0.25, 0.3, 0.35, 0.4, 0.45, 0.5, 0.55),
                ),
            ]:
                post(
                    f"{k}{n}",
                    a.rolling(n, min_periods=max(1, int(np.ceil(0.8 * n)))).mean(),
                    limits if n in (1, 3, 5, 10, 20) else (),
                )
            post(
                f"score_mean_delta{n}",
                (m.score - m.score.shift(1).rolling(n).mean()) / 100,
            )
            post(f"brok{n}", m.broken.rolling(n).mean())
            post(f"board{n}", m.board.rolling(n).mean())
            for label, xs in (("unit", m.per_amount), ("amt", m.amount)):
                for t in (10, 15, 20, 25, 30, 40, 60, 120, 180, 240):
                    if t > n:
                        post(
                            f"{label}_ratio{n}_{t}",
                            xs.rolling(n).mean() / xs.shift(1).rolling(t).mean(),
                        )
                    if t in (60, 120, 180, 240) and n in (5, 10, 15, 20):
                        post(
                            f"{label}_pct{n}_{t}",
                            xs.rolling(n).mean().rolling(t).rank(pct=True),
                        )
        for key, a in (
            ("hot", m["count"]),
            ("board", m.board),
            ("pairs", m.m_multi),
            ("break", m.broken),
            ("strength", m.follow),
            ("mkt", m.m_hits),
            ("conc", m.concentration),
        ):
            for look in (3, 10):
                sm = a.rolling(look).mean()
                for win in (60, 240):
                    v = (
                        sm.rolling(win, min_periods=int(0.8 * win))
                        .rank(pct=True)
                        .where(sm.notna())
                    )
                    post(
                        f"rel_{key}{look}_{win}",
                        v,
                        (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9),
                    )
        for i, v in enumerate(
            (m.score, m.advance, m.strong_share, m.up_share, m.per_amount, m.above20)
        ):
            short = v.rolling(3).mean()
            post(
                f"rising{i}",
                (short > v.rolling(20).mean().shift(1))
                .astype(float)
                .where(v.shift(20).notna()),
            )
        post(
            "rising",
            pd.DataFrame([self.values[f"rising{i}"] for i in range(6)]).T.sum(
                axis=1, min_count=6
            ),
            (1, 2, 3, 4, 5, 6),
        )


def rule(op, v, cond=None, side="all"):
    r = {"op": op, "val": v}
    if cond:
        r["if"] = cond
    if side != "all":
        r["side"] = side
    return r


def spec(*rules):
    return {"rules": list(rules)}


def joint(*states, need=None):
    return {"states": list(states), "need": len(states) if need is None else need}


def change(b):
    for k, cuts in b.new.items():
        for side, direction in product(["all", "a", "b"], [1, -1]):
            for op, val in (
                ("skip", 0),
                ("cut", 0.25),
                ("hold", [8, 6]),
                ("hold", [4, 3]),
                ("profit", 6),
            ):
                for cut in cuts:
                    yield spec(rule(op, val, [k, cut, direction], side))
    # 成交额急缩时换用更低仓位或暂缓领涨。
    for group, a, u in product(
        ("amt", "unit"), (1, 2, 3, 4, 5, 7), (10, 15, 20, 25, 30, 40, 60)
    ):
        for op, val in (("cut", 0.25), ("skip", 0)):
            for z in (0.80, 0.85, 0.875, 0.90, 0.925, 0.95, 0.975, 1.0):
                yield spec(rule(op, val, [f"{group}_ratio{a}_{u}", z, -1], "a"))
    # 突破时情绪转强，延长最大持有期。区分单日差和对过去均值的差。
    for name, n, days in product(
        ("chg_score", "score_mean_delta"),
        (1, 2, 3, 4, 5, 7, 10, 15, 20),
        (5, 6, 7, 8, 9),
    ):
        for z in (0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30, 0.35):
            yield spec(rule("hold", [6, days], [name + str(n), z, 1], "b"))
    for a, t, k in product((5, 10, 15, 20), (60, 120, 180, 240), ("amt", "unit")):
        for A, B in product((6, 7, 8), (4, 5, 6, 7)):
            if A == 6 and B == 4:
                continue
            for z in (0.3, 0.4, 0.5, 0.6, 0.7):
                yield spec(rule("hold", [A, B], [f"{k}_pct{a}_{t}", z, 1]))
    for n in (1, 2, 3, 4, 5, 7, 10, 15, 20):
        for op, val in (("cut", 0.25), ("skip", 0), ("thin", 0.5)):
            for z in (8, 9, 10, 11, 12, 13, 14, 15, 16):
                yield spec(rule(op, val, [f"board{n}", z, 1]))
        for A, B in product((6, 7, 8), (4, 5, 6, 7)):
            if A == 6 and B == 4:
                continue
            for z in (15, 20, 22, 25, 28, 30, 35):
                yield spec(rule("hold", [A, B], [f"brok{n}", z, -1]))
    for i in (1, 9, 11):
        for k, z in product(
            ("vol10_1", "amt_ratio5_60", "amt_ratio3_20"),
            (0.95, 1.0, 1.05, 1.1, 1.15, 1.2, 1.25),
        ):
            for v in (0.15, 0.2, 0.25, 0.3, 0.35):
                yield spec(rule("secondary", i, joint([k, z, 1], ["wide1", v, -1])))


def screen():
    b = ResearchBook(load().section(20170101, CUTOFF))
    specs = [{}, *change(b)]
    print(len(specs), "含基准", len(b.new), "新指标组", flush=True)
    stats, sz = evaluate(b, specs)
    d = save_screen("refine", specs, stats, sz)
    df = d[d.eligible & (d.positive >= 2)].sort_values("robust", ascending=False)
    print(len(df), "通过", flush=True)
    for r in df.groupby("op", sort=False).head(1).itertuples():
        print(
            r.i,
            js(specs[r.i]),
            np.round([r.robust, r.dev, r.nav, r.dd, r.dnav, r.ddd], 3),
        )


if __name__ == "__main__":
    screen()

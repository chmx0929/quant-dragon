"""原首名的形态、同群强弱与仓位/持有期的逐项比较。"""

from __future__ import annotations
import numpy as np
from .learning import DynamicBook
from .refine import rule, spec
from .development import load, evaluate, save_screen, CUTOFF, js


class StockBook(DynamicBook):
    def __init__(self, x):
        super().__init__(x)
        # 只用于原首名。在更换股票或分支的组合中，不复用旧股票的个股状态。
        f = x.features[np.abs(self.base[:, 0].astype(int))].astype(float)
        self.stock_levels = {}

        def add(name, v, cuts):
            v[self.base[:, 0] == 0] = np.nan
            self.values[name] = v
            self.stock_levels[name] = cuts

        for i, key, cuts in [
            (0, "gain", (4, 5, 6, 7, 8, 9)),
            (1, "gain3", (3, 5, 7, 10, 12, 15)),
            (2, "gain5", (3, 5, 7, 10, 12, 15)),
            (4, "gain20", (0, 5, 10, 15, 20, 25)),
            (5, "body", (1, 2, 3, 4, 5, 6, 7, 8)),
            (6, "location", (0.70, 0.75, 0.80, 0.85, 0.90, 0.95)),
            (7, "turnover", (2, 3, 5, 8, 10, 15, 20)),
            (9, "volume", (1.5, 2, 2.5, 3, 4, 5, 6)),
            (12, "ma5", (4, 5, 6, 7, 8, 9, 10, 12)),
            (14, "ma20", (0, 5, 8, 10, 12, 15, 20)),
            (19, "previous", (-3, 0, 2, 4, 6, 8)),
            (25, "rho", (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8)),
            (28, "g1", (1, 2, 3, 4, 5, 6)),
            (29, "g3", (1, 2, 3, 5, 7, 10, 12)),
            (30, "g5", (0, 2, 5, 7, 10, 15)),
            (32, "g20", (0, 5, 10, 15, 20, 25)),
            (33, "peers", (0.6, 0.7, 0.8, 0.9, 1.0)),
        ]:
            # 使用行情特征的 float32 边界，避免把恰好相等错判成过线。
            add("pick_" + key, f[:, i], tuple(float(np.float32(c)) for c in cuts))
        for i, k, tag in [(0, 28, "d1"), (1, 29, "d3"), (2, 30, "d5"), (4, 32, "d20")]:
            add("edge_" + tag, f[:, i] - f[:, k], (-3, 0, 2, 4, 6, 8, 10))
        add("pick_accel", f[:, 0] - f[:, 19] / 4, (2, 3, 4, 5, 6, 7, 8))
        add("peer_accel", f[:, 28] - (f[:, 30] - f[:, 28]) / 4, (0, 1, 2, 3, 4, 5))
        add("excess_mkt", f[:, 0] - x.frame["median"].to_numpy(), (2, 3, 4, 5, 6, 7, 8))
        add("peer_excess", f[:, 28] - x.frame["median"].to_numpy(), (0, 1, 2, 3, 4, 5))
        add(
            "amount_edge",
            f[:, 9] / x.frame.market_vol.to_numpy(),
            (1, 1.5, 2, 2.5, 3, 4, 5),
        )


def singles(b):
    for k, levels in b.stock_levels.items():
        for side in ("a", "b", "all"):
            for op, val in (
                ("skip", 0),
                ("cut", 0.25),
                ("cheaper", 100),
                ("hold", [8, 6]),
                ("hold", [4, 3]),
                ("trail", 4),
                ("profit", 6),
            ):
                for delta in (1, -1):
                    for v in levels:
                        yield spec(rule(op, val, [k, v, delta], side))


def screen():
    b = StockBook(load().section(20170101, CUTOFF))
    specs = [{}, *singles(b)]
    stats, sz = evaluate(b, specs)
    d = save_screen("cross", specs, stats, sz)
    top = d[d.eligible & (d.positive >= 2)].sort_values("robust", ascending=False)
    print("通过", len(top), flush=True)
    for r in top.groupby("op", sort=False).head(1).itertuples():
        print(
            r.i,
            js(specs[r.i]),
            np.round([r.robust, r.dev, r.nav, r.dd, r.dnav, r.ddd], 3),
        )


if __name__ == "__main__":
    screen()

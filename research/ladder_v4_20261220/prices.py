"""与首轮相同的逐日撮合，扩大原 S 的买价、到期卖价和预算。"""

from itertools import product
import numpy as np
import pandas as pd
from .signals import B, S, GATES, ANCHOR, factor, adapt, CENTER, exposure
from .grid import Scan, pick
from research.auction_v4_20261219.reoffer import policy
from research.auction_v4_20261219.combine import heat_flags


def templates(scan, train):
    cases = [(B, "original", "none", 100), (S, "original", "legacy", 50)]
    cases.extend((name, "original", name, 50) for name in ANCHOR)
    for label, kind in [("A", "soft"), ("F", "replace"), ("J", "skip")]:
        r = pick(train, kind)
        cases.append((label, r.gate, r.cond, int(r.keep)))
    cases.extend((gate, gate, "none", 100) for gate in GATES[1:])
    assert len(cases) == 12
    return cases


def flag(u, cond):
    return heat_flags(u.a)[1] if cond == "legacy" else u.flags(cond, *CENTER)


def prices(u, cases):
    flags = []
    items = []
    plans = []
    plan_ids = {}
    ranges = {}
    info = []
    bids = [0, 10, 25]
    sales = [(0, 0), *product((10, 25, 40), (1, 2, 3))]
    rules = [policy(*k) for k in sales]
    sizing = [
        *product((10, 14, 20), (3.0, 4.0, 5.0), (0.25, 0.5, 0.75), (0.95, 1.0)),
        (14, 4.0, 0.0, 0.95),
        (14, 4.0, 0.0, 1.0),
    ]
    assert len(sizing) == 56
    for ix, (name, gate, cond, keep) in enumerate(cases):
        flags.append(flag(u, cond))
        for n, beta, slope, cash in sizing:
            for discount in bids:
                signature = (gate, n, beta, slope, cash, discount)
                if signature not in plan_ids:
                    p = u.books[gate].p.copy()
                    if (gate, n) not in ranges:
                        ranges[gate, n] = factor(u.books[gate], n)[1]
                    k = exposure(ranges[gate, n], beta, slope, cash)
                    p[:, 1] -= discount
                    p[:, 5:7] *= k[:, None]
                    plan_ids[signature] = len(plans)
                    plans.append(p)
                idx = plan_ids[signature]
                for sale, (raise_bp, wait) in enumerate(sales):
                    items.append((idx, ix, keep, sale))
                    info.append(
                        (
                            name,
                            gate,
                            cond,
                            keep,
                            discount,
                            raise_bp,
                            wait,
                            n,
                            beta,
                            slope,
                            cash,
                        )
                    )
    return (
        pd.DataFrame(
            info,
            columns="template gate cond keep discount bp wait length target slope reserve".split(),
        ),
        np.array(plans),
        np.array(flags),
        np.array(items, np.int32),
        np.array(rules, float),
    )


def design(u, row):
    book = u.books[row.gate]
    k = factor(book, int(row.length), row.target, row.slope, row.reserve)[0]
    b, (v, _, w) = adapt(book, k, row.keep, flag(u, row.cond), row.discount)
    return b, (v, policy(int(row.bp), int(row.wait)), w)


class Deals(Scan):
    def __init__(self, u, cases):
        super().__init__(u, prices(u, cases))
        self.baseidx = int(
            self.meta.index[
                self.center()
                & self.meta.template.eq(B)
                & self.meta.discount.eq(0)
                & self.meta.bp.eq(25)
                & self.meta.wait.eq(2)
            ][0]
        )

    def row(self, idx):
        return design(self.u, self.meta.loc[idx])

    def diff(self, start, stop):
        views = []
        for m in ("matched", "direct"):
            t = self.evaluate(start, stop, m).score.to_numpy()
            views.append(t - t[self.baseidx])
        return np.minimum(*views)

    def center(self):
        meta = self.meta
        return (
            (meta.length == 14)
            & (meta.target == 4)
            & (meta.slope == 0.5)
            & (meta.reserve == 1.0)
        )

    def calibrate(self, periods):
        assert abs(sum(w for _, _, w in periods) - 1) < 1e-9
        z = sum(self.diff(start, end) * w for start, end, w in periods)
        key = ["template", "gate", "cond", "keep", "discount", "bp", "wait"]
        m = self.meta.copy()
        m["val"] = z
        grouped = m[m.slope > 0].groupby(key, sort=False)
        table = grouped.val.agg(n="size", lower="min", median="median", upper="max")
        assert table.n.eq(54).all()
        table["q25"] = grouped.val.quantile(0.25)
        table["q75"] = grouped.val.quantile(0.75)
        table["agg"] = ((table.q25 + table["median"]) * 0.5).round(11)
        ctr = m[self.center()].reset_index().set_index(key)
        table["id"] = ctr["index"]
        table["center"] = ctr.val
        table = table.reset_index()
        table["diff_bp"] = (table.bp - 25).abs()
        table["diff_wait"] = (table.wait - 2).abs()
        return table.sort_values(
            ["agg", "discount", "diff_bp", "diff_wait", "id"],
            ascending=[False, True, True, True, True],
            kind="stable",
        ).reset_index(drop=True)

    def selections(self, table):
        return {
            k: int(tab.iloc[0].id)
            for k, tab in [
                ("price_all", table),
                ("price_original", table[table.discount == 0]),
                (
                    "price_replaced",
                    table[(table.discount == 0) & (table.gate != "original")],
                ),
                (
                    "price_cut",
                    table[
                        (table.discount == 0)
                        & (table.cond != "none")
                        & (table.cond != "legacy")
                        & (table.keep > 0)
                    ],
                ),
            ]
        }

    @staticmethod
    def title(row):
        return f"{row.template}|buy-{int(row.discount)}|sell+{int(row.bp)}x{int(row.wait)}|TR{int(row.length)}@{row.target:g}x{row.slope:g}|{row.reserve:g}"

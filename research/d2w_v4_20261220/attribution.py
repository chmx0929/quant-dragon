"""仓位、买价、退出三个模块的完整交换。每条路径从同一日空仓滚动，按所有六种加入次序取平均。"""

from __future__ import annotations

from itertools import permutations, product

import numpy as np
import pandas as pd

from research.board_v4_20261220.accounts import brief, daily
from research.ladder_v4_20261220.focus import series

from .accounts import OUTSIDE, STUDY
from .designs import D2, FIXED, MAIN, G, R, Rule, decode, encode
from .edge import PERIODS

CHECK = (*STUDY, *OUTSIDE, "Safety", "AllWeather")


def combinations(lab, index):
    values = []
    effects = []
    margins = []
    for dest in (
        "APE",
        "Best",
        "Stable",
        "Balance",
        "Lean",
        "Guard",
        "Safety",
        "AllWeather",
    ):
        end = decode(index[dest])
        rules = {
            k: Rule(
                *(end[:2] if "P" in k else D2[:2]),
                *(end[2:7] if "E" in k else D2[2:7]),
                *(end[7:] if "A" in k else D2[7:]),
            )
            for k in FIXED
        }
        assert rules["APE"] == end and rules["D2"] == D2
        for start, mode in PERIODS:
            metrics = {}
            info = dict(start=start, mode=mode, dest=dest)
            for k, r in rules.items():
                b = brief(lab.make(r), start, mode)
                metrics[k] = np.array(
                    [b["gain"], np.log1p(b["gain"]), b["dd"], b["win"], b["n"]]
                )
                values.append(
                    dict(
                        **info,
                        tag=k,
                        id=encode(r),
                        **r._asdict(),
                        **{f: b[f] for f in ("gain", "dd", "w", "win", "n")},
                    )
                )
            prefix = "gain log dd win trades".split()
            bypart = {k: [] for k in "APE"}
            for order in permutations("APE"):
                key = "D2"
                for v in order:
                    prev = key
                    key = "".join(z for z in "APE" if z in key + v)
                    dif = metrics[key] - metrics[prev]
                    bypart[v].append(dif)
                    margins.append(
                        dict(
                            **info,
                            sequence="".join(order),
                            step=v,
                            before=prev,
                            after=key,
                            **dict(zip(prefix, dif)),
                        )
                    )
            combined = np.zeros(5)
            for key, arr in bypart.items():
                effect = np.mean(arr, axis=0)
                combined += effect
                effects.append(
                    dict(
                        **info,
                        step=key,
                        share=effect[1] / (metrics["APE"][1] - metrics["D2"][1])
                        if metrics["APE"][1] != metrics["D2"][1]
                        else np.nan,
                        **dict(zip(prefix, effect)),
                    )
                )
            np.testing.assert_allclose(
                combined, metrics["APE"] - metrics["D2"], atol=1e-11
            )
    return dict(
        factorial=pd.DataFrame(values),
        order_effects=pd.DataFrame(margins),
        allocation=pd.DataFrame(effects),
    )


def trace(trades):
    bridge = []
    details = []
    bybranch = []
    for start in (G, R, MAIN):
        d = trades[trades.start == start].copy()
        d["log"] = np.log1p(d.account)
        split = d[d.tag.isin(CHECK)]
        for (tag, leg), x in split.groupby(["tag", "leg"]):
            bybranch.append(
                dict(
                    tag=tag,
                    start=start,
                    lead=leg == 0,
                    n=len(x),
                    win=(x.stock > 1.0e-11).mean(),
                    log=x.log.sum(),
                    gain=np.expm1(x.log.sum()),
                    avg=x.used.mean(),
                    stock=x.stock.mean(),
                    days=x.days_to_sale.mean(),
                    low=(x.reserved < 0.32).sum(),
                )
            )
        for tag, ref in product(CHECK, ("D2", "A", "APE", "W")):
            if tag == ref:
                continue
            left = d[d.tag == tag].set_index("buy")
            right = d[d.tag == ref].set_index("buy")
            same = left.index.intersection(right.index)
            np.testing.assert_array_equal(left.loc[same].code, right.loc[same].code)
            add = left.index.difference(same)
            remove = right.index.difference(same)
            x, y = left.loc[same], right.loc[same]
            total = left.log.sum() - right.log.sum()
            shared = x.log.sum() - y.log.sum()
            # 对共同交易分别套用两条占用比例和标的收益，平分交叉项。
            lxy = np.log1p(x.used * y.stock)
            lyx = np.log1p(y.used * x.stock)
            budget = ((x.log - lyx) + (lxy - y.log)).sum() / 2
            stock = ((x.log - lxy) + (lyx - y.log)).sum() / 2
            assert np.isclose(budget + stock, shared)
            extra = left.loc[add].log.sum()
            avoid = -right.loc[remove].log.sum()
            assert np.isclose(extra + avoid + shared, total)
            meta = dict(tag=tag, base=ref, start=start)
            bridge.append(
                dict(
                    **meta,
                    common=len(x),
                    added=len(add),
                    removed=len(remove),
                    different_exit=(x.sell != y.sell).sum(),
                    different_paid=(x.paid != y.paid).sum(),
                    different_sell_price=(x.exit_price != y.exit_price).sum(),
                    new=extra,
                    avoid=avoid,
                    budget=budget,
                    stock=stock,
                    total=total,
                    relative=np.expm1(total),
                )
            )
            vars = [
                "name",
                "code",
                "signal",
                "sell",
                "paid",
                "exit_price",
                "bid",
                "ask",
                "reserved",
                "used",
                "stock",
                "account",
                "log",
            ]
            joined = left[vars].join(right[vars].add_suffix("_ref"), how="outer")
            joined["amount"] = joined.log.fillna(0) - joined.log_ref.fillna(0)
            joined["group"] = np.where(
                joined.sell.isna(),
                "removed",
                np.where(joined.sell_ref.isna(), "added", "common"),
            )
            details.append(joined.reset_index().assign(**meta))
    return dict(
        branch=pd.DataFrame(bybranch),
        bridge=pd.DataFrame(bridge),
        bridge_trades=pd.concat(details, ignore_index=True),
    )


def switching(lab, q, index):
    """将风险日期与跳过动作分开。撤回某一天的动作，完整保留当日及其之前已经成交的结果。"""
    rows = []
    diff = []
    risk = {"D2": lab.mask, "K": series(lab.u, "K")}
    for name in ("D2", "A", "APE", "Best", "Stable", "Lean", "Safety", "AllWeather"):
        r = decode(index[name])
        for src, hit in risk.items():
            for keep in (0.0, 0.25, 0.5, 0.75, 1.0):
                item = lab.make(r, flag=hit, keep=keep, skip=keep == 0)
                for start, mode in PERIODS:
                    x = brief(item, start, mode)
                    rows.append(
                        dict(
                            tag=name,
                            mask=src,
                            keep=keep,
                            start=start,
                            mode=mode,
                            **{
                                c: x[c]
                                for c in (
                                    "w",
                                    "n",
                                    "win",
                                    "gain",
                                    "dd",
                                    "orders",
                                    "held",
                                )
                            },
                        )
                    )
                if (src, keep) not in (("K", 0), ("D2", 0.5)):
                    continue
                f = daily(item, G)
                if src == "D2" or name == "APE":
                    pd.testing.assert_frame_equal(
                        f, daily(q[name if src == "D2" else "W"], G)
                    )
                for j in np.flatnonzero(hit & (lab.a.p[:, 0] != 0) & (lab.days >= G)):
                    weaker = hit.copy()
                    weaker[j] = False
                    alt = lab.make(r, flag=weaker, keep=keep, skip=keep == 0)
                    g = daily(alt, G)
                    signal = int(lab.days[j])
                    upto = f.index[f.index <= signal]
                    np.testing.assert_array_equal(
                        f.loc[upto, ["nav", "bought", "sold", "held"]],
                        g.loc[upto, ["nav", "bought", "sold", "held"]],
                    )
                    z = brief(alt, G)
                    diff.append(
                        dict(
                            tag=name,
                            mask=src,
                            signal=signal,
                            code=lab.a.x.stocks[abs(int(lab.a.p[j, 0]))],
                            was_held=f.held.loc[signal],
                            new_order=g.order.loc[signal],
                            filled=g.bought.shift(-1, fill_value=0).loc[signal],
                            relative=g.nav.iat[-1] / f.nav.iat[-1] - 1,
                            own_may=g.bought.loc[20260512],
                            **{c: z[c] for c in ("gain", "dd", "n", "win")},
                        )
                    )
    return dict(rule_swap=pd.DataFrame(rows), toggle=pd.DataFrame(diff))


def run(lab, q, index, trades):
    return {**combinations(lab, index), **trace(trades), **switching(lab, q, index)}

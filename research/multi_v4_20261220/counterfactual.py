"""日历故障、头部集中和次仓增益。每个冲击都从同一起点重算持仓和可用资金。"""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd
from numba import njit, prange

from .engine import FIELDS, clock, sim, walk
from .joint import single
from .universe import G


@njit(cache=True, parallel=True)
def batch(t, b, ix, lo, mode, shock):
    out = np.empty((len(shock), 7))
    for i in prange(len(shock)):
        val, _ = walk(t, b, ix, lo, len(t.day), mode, shock[i], False)
        for j in range(7):
            out[i, j] = val[j]
    return out


def stress(t, rule, shocks, mode=0):
    b, x = clock(t, rule)
    return batch(t, b, x, t.day.searchsorted(G), mode, shocks)


def remove(t, dates, side=0):
    hurt = np.zeros((len(t.day), 2), np.int32)
    hurt[t.day.searchsorted(np.asarray(dates, int)), side] = -1
    return hurt


def opportunities(a, q, out):
    tx = out["trades"]
    events = out["decisions"]
    m = out["marks"]
    rows = []
    summary = []
    base = {
        "Pair": "D2",
        "Half": "D2",
        "Triple": "D2",
        "Four": "D2",
        "Protect": "S",
        "joint_Protect": "joint_S",
        "MixTogether": "MixSolo",
        "SideD2": "D2",
        "SideW": "W",
        "RollTogether": "ClosedRoll",
        "MixAll": "Base_MixAll",
        "MixOnlyD2": "Base_MixOnlyD2",
        "MixDelta": "Base_MixDelta",
        "MixBestVol": "Base_MixBestVol",
        "MixRich": "Base_MixRich",
        "MixOnlyW": "Base_MixOnlyW",
        "PrBoth": "Base_PrBoth",
    }
    from .audit import slow

    for k, ref in base.items():
        if k not in q:
            continue
        matrix = tx[tx.tag == k]
        known = tx[tx.tag == ref]
        r = q[k]
        if not isinstance(r, dict) and k not in ("Pair", "Triple", "Four"):
            assert single(r) == q[ref]
        if not len(known):
            known = slow(a, q[ref])[1]["trades"]
        total = np.log1p(sim(a.tape, r, keep=False)["gain"])
        initial = np.log1p(sim(a.tape, q[ref], keep=False)["gain"])
        common = matrix.merge(
            known,
            on=["buy", "symbol"],
            suffixes=("_multi", "_single"),
            how="outer",
            indicator=True,
        )
        for z in common.to_dict("records"):
            amount = 0.0 if z["_merge"] == "right_only" else z["log_multi"]
            before = 0.0 if z["_merge"] == "left_only" else z["log_single"]
            rows.append(
                dict(
                    tag=k,
                    baseline=ref,
                    code=z["symbol"],
                    buy=z["buy"],
                    name=(
                        z["name_single"]
                        if z["_merge"] == "right_only"
                        else z["name_multi"]
                    ),
                    source=z["_merge"],
                    additional=z["add_multi"],
                    single=before,
                    multi=amount,
                    delta=amount - before,
                )
            )
        both = common[common["_merge"] == "both"]
        add = common[common["_merge"] == "left_only"]
        gone = common[common["_merge"] == "right_only"]
        commonlog = both.log_multi.sum() - both.log_single.sum()
        addlog = add.log_multi.sum()
        lost = gone.log_single.sum()
        left = total - initial - (commonlog + addlog - lost)
        dec = events[events.tag == k]
        little = matrix[matrix["add"]]
        ids = m[(m.tag == k) & m["add"]].groupby("signal").buy.any().sum()
        summary.append(
            dict(
                tag=k,
                baseline=ref,
                common=len(both),
                added=len(add),
                lost=len(gone),
                in_secondary=len(little),
                extra_filled=ids,
                extra_win=(little.stock > 0).sum(),
                same_days=both.sell_multi.eq(both.sell_single).sum(),
                log_primary=initial,
                log_multi=total,
                log_diff=total - initial,
                log_common=commonlog,
                log_add=addlog,
                log_lost=lost,
                log_open=left,
                blocked=(dec.why == "same").sum(),
                funds=(dec.why == "cash").sum(),
                full=(dec.why == "full").sum(),
                overlap=int(little.prev_pending.sum()),
            )
        )
    return dict(bridge=pd.DataFrame(rows), bridge_sum=pd.DataFrame(summary))


def heads(a, q, tx):
    t = a.tape
    rows = []
    key = []
    for tag, r in q.items():
        group = tx[tx.tag == tag]
        worst = group[group["log"] > 0].sort_values("log", ascending=False)
        for subset, samp in [
            ("all", worst),
            ("extra", worst[worst["add"]]),
            ("W", tx[tx.tag == "W"].nlargest(5, "log")),
        ]:
            total = np.log1p(sim(t, r, keep=False)["gain"])
            for n in (1, 2, 3, 5):
                if len(samp) < n:
                    continue
                chosen = samp.iloc[:n]
                g = group[group.buy.isin(chosen.buy)]
                fixed = g["log"].sum()
                stocks = np.isin(t.code, np.unique(chosen.c))
                all_dates = t.day[np.flatnonzero(stocks[:-1]) + 1]
                for variant, dates in [
                    ("day", chosen.buy.to_list()),
                    ("stock", all_dates),
                ]:
                    y = sim(t, r, G, shock=remove(t, dates), keep=False)
                    rows.append(
                        dict(
                            tag=tag,
                            group=subset,
                            top=n,
                            rule=variant,
                            days="|".join(map(str, chosen.buy)),
                            names="|".join(chosen.name),
                            fixed=np.expm1(total - fixed),
                            fixed_share=fixed / total,
                            **y,
                        )
                    )
        for day in (
            20241015,
            20241127,
            20250520,
            20250819,
            20260508,
            20260512,
            20260901,
        ):
            for side in (0, 1):
                y = sim(t, r, shock=remove(t, [day], side), keep=False)
                key.append(dict(tag=tag, day=day, side=side, **y))
    return dict(removed=pd.DataFrame(rows), key_orders=pd.DataFrame(key))


def failures(a, q):
    # 同一无法按时确认的日期影响所有策略。日历由时间索引构造，不随交易笔数变动。
    t = a.tape
    days = t.day
    lo = days.searchsorted(G)
    possible = np.flatnonzero((days >= G) & (t.code >= 0))
    possible = possible[possible + 1 < len(days)] + 1
    blocks = np.array(list(combinations(possible, 2)), np.int32)
    pairs = np.zeros((len(blocks), len(days), 2), dtype=np.int8)
    pairs[np.arange(len(blocks))[:, None], blocks, 0] = -1
    miss = {}
    for side, dates in ((0, possible), (1, np.arange(lo + 1, len(days)))):
        x = np.zeros((len(dates), len(days), 2), np.int8)
        x[np.arange(len(x)), dates, side] = -1
        miss[("once", side)] = x, days[dates]
    rng = np.random.default_rng(20261220091)
    chance = rng.random((4096, len(days) - lo))
    for p in (0.05, 0.10):
        m = np.zeros((len(chance), len(days), 2), np.int8)
        m[:, lo:, :] = -np.int8((chance < p)[:, :, None])
        miss[("common", int(p * 100))] = m, None
    miss[("pairs", 0)] = pairs, None
    rows = []
    diff = []
    once = []
    for (family, side), (h, dates) in miss.items():
        paths = {tag: stress(t, r, h) for tag, r in q.items()}
        for tag, result in paths.items():
            g = result[:, 1]
            worst = np.argmin(g)
            best = np.argmax(g)
            inf = (
                days[blocks[worst]]
                if family == "pairs"
                else ([dates[worst], 0] if dates is not None else [0, 0])
            )
            rows.append(
                dict(
                    group=family,
                    side=side,
                    tag=tag,
                    n=len(g),
                    worst=g[worst],
                    best=g[best],
                    first=inf[0],
                    second=inf[1],
                    dd=result[worst, 2],
                    maxdd=result[:, 2].max(),
                    p05=np.quantile(g, 0.05),
                    median=np.median(g),
                    p95=np.quantile(g, 0.95),
                    min_sharpe=result[:, 6].min(),
                    mid_sharpe=np.median(result[:, 6]),
                    med_win=np.median(result[:, 3]),
                )
            )
            if dates is not None:
                once.append(
                    pd.DataFrame(result, columns=FIELDS[:7]).assign(
                        side=side, tag=tag, day=dates
                    )
                )
            # 每个基准使用完全相同的两日漏单或故障路径；只有确实影响至少一方的日期另列。
            for ref in ("v4", "D2", "W", "S", "MixSolo"):
                if ref == tag:
                    continue
                y = paths[ref]
                base = sim(t, q[ref], keep=False)
                z = sim(t, q[tag], keep=False)
                moved = (np.abs(g - z["gain"]) > 1.0e-10) | (
                    np.abs(y[:, 1] - base["gain"]) > 1.0e-10
                )
                better = g > y[:, 1] + 1.0e-10
                sr = result[:, 6] > y[:, 6] + 1.0e-10
                diff.append(
                    dict(
                        group=family,
                        side=side,
                        tag=tag,
                        ref=ref,
                        all=len(g),
                        changed=int(moved.sum()),
                        win=int(better.sum()),
                        risk=int(sr.sum()),
                        moved_win=int((better & moved).sum()),
                        moved_risk=int((sr & moved).sum()),
                        raw=z["gain"] - base["gain"],
                        least=np.min(g - y[:, 1]),
                        most=np.max(g - y[:, 1]),
                        flips=int(
                            (
                                (g - y[:, 1]) * (z["gain"] - base["gain"]) < -1.0e-10
                            ).sum()
                        ),
                    )
                )
    return dict(
        faults=pd.DataFrame(rows),
        fault_pairs=pd.DataFrame(diff),
        once=pd.concat(once, ignore_index=True),
    )

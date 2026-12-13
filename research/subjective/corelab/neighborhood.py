"""只检查本次三组龙头规则的参数脆弱性，不用这些结果替代已冻结方案。"""

from __future__ import annotations

from itertools import product

import numpy as np
import pandas as pd

from . import ledger
from .census import evidence
from .common import END, OUT, PERIODS, PRIMARY, period, read
from .grid import cache, init
from .robust import summarize
from .waiting import confirmations


def alternatives(p, rows, base):
    # 这里独立计算价格位置和波动，供对照，基准点必须与原表完全一致。
    adj = pd.DataFrame(p.close * p.factor)
    high = pd.DataFrame(p.high * p.factor).rolling(250, min_periods=220).max().shift(1)
    depth = (adj / high).to_numpy()
    role = (rows[:, 5] & 1) > 0 if base["role"] == 1 else rows[:, 5] > 0
    r = rows[(rows[:, 3] == base["event"]) & role & (rows[:, 4] >= 51)]
    d, j = r[:, 0], r[:, 1]
    keep = (d - p.listed[j] >= 250) & (depth[d, j] <= 0.525 + 1e-12)
    sub = r[keep]
    s, j = sub[:, 0], sub[:, 1]
    allowed = depth[s, j]
    for vol in (15, 20, 25):
        v = adj.pct_change(fill_method=None).rolling(vol).std().to_numpy()
        rank = np.round(v[s, j], 12)
        ranking = np.lexsort((sub[:, 2], sub[:, 4], j, rank, s))
        for age, cut in product((51, 61, 71), (0.475, 0.5, 0.525)):
            rows = sub[ranking]
            ok = (rows[:, 4] >= age) & (allowed[ranking] <= cut + 1e-12)
            yield vol, age, cut, rows[ok]


def inspect(p, src, archive, reference, rules):
    rows, _, index, _ = archive
    signals = confirmations(p, index)[rules["wave"]["event"]]
    for vol, age, cut, book in alternatives(p, rows, rules["frozen"]):
        for condition in (0.225, 0.25, 0.275):
            gates = p.gates.copy()
            gates[2] = p.breadth <= condition
            for label, rule in rules.items():
                base = 10000 if rule["limit"] == 2 else 10200
                for hold, cap in product((9, 10, 11), (base - 50, base, base + 50)):
                    center = (vol, age, cut, condition, hold, cap) == (
                        20,
                        61,
                        0.5,
                        0.25,
                        10,
                        base,
                    )
                    for when in ("long", "review"):
                        trace, positions, _, _ = ledger.replay(
                            p,
                            index,
                            book,
                            rule,
                            period(p.days, *PERIODS[when]),
                            gates=gates,
                            custom_bp=cap,
                            custom_days=hold,
                            wave=signals if label == "wave" else None,
                        )
                        result = summarize(trace[:, 0], positions)
                        if center:
                            target = reference.loc[(src, label, when)]
                            for field in ("total", "dd", "closed", "wins", "open"):
                                np.testing.assert_allclose(
                                    result[field], target[field], rtol=0, atol=1e-6
                                )
                        yield dict(
                            strategy=label,
                            source=src,
                            period=when,
                            vol=vol,
                            age=age,
                            cut=cut,
                            breadth=condition,
                            hold=hold,
                            cap_bp=cap,
                            center=center,
                            **result,
                        )


def neighborhood(threads=8):
    evidence()
    rules = {
        k: v["rule"]
        for k, v in read(OUT / "leaders.json")["paths"].items()
        if k in ("frozen", "balanced")
    }
    rules["wave"] = read(OUT / "wave_leader.json")["rule"]
    if not all(
        (v["event"], v["role"], v["age"], v["entry"], v["rank"], v["market"])
        == (1, 1, 3, 10, 3, 2)
        for v in rules.values()
    ):
        raise ValueError("本次诊断与方案不符")
    reference = pd.concat(
        [pd.read_csv(OUT / name) for name in ("descriptive.csv", "wave_stats.csv")]
    ).set_index(["source", "strategy", "period"])
    p, _ = init(END, threads)
    results = []
    for src in PRIMARY:
        for i, row in enumerate(inspect(p, src, cache(p, src), reference, rules)):
            if i % 486 == 0:
                print(src, i, flush=True)
            results.append(row)
    data = pd.DataFrame(results)
    data.to_csv(OUT / "neighborhood.csv", index=False, encoding="utf-8-sig")
    stats = []
    for keys, sub in data.groupby(["strategy", "source", "period"]):
        stats.append(
            dict(
                zip(("strategy", "source", "period"), keys),
                count=len(sub),
                positive=int((sub.total > 0).sum()),
                both=int(((sub.total > 0) & (sub.win >= 55)).sum()),
                win_median=sub.win.median(),
                ret_median=sub.total.median(),
                dd_median=sub.dd.median(),
                p10=sub.total.quantile(0.1),
                p90=sub.total.quantile(0.9),
                baseline=sub.loc[sub.center, "total"].iloc[0],
            )
        )
    pd.DataFrame(stats).to_csv(
        OUT / "robustness.csv", index=False, encoding="utf-8-sig"
    )


def bracket(threads=8):
    """周二止盈止损组的邻近值。仅描述完整分布和中心值，不能再按结果挑阈值。"""
    evidence()
    rule = read(OUT / "consistency.json")["paths"]["annual"]["rule"]
    if (
        rule["event"],
        rule["role"],
        rule["age"],
        rule["entry"],
        rule["rank"],
        rule["exit"],
    ) != (1, 0, 3, 10, 3, 7):
        raise ValueError("本诊断只供周二退出组")
    target = (
        pd.read_csv(OUT / "consistent_stats.csv")
        .query("strategy=='annual'")
        .set_index(["source", "period"])
    )
    p, _ = init(END, threads)
    out = []
    for src in PRIMARY:
        rows, _, index, _ = cache(p, src)
        for v, age, level, b in alternatives(p, rows, rule):
            for take, loss, days, limit in product(
                (6, 7, 8), (4, 5, 6), (9, 10, 11), (10150, 10200, 10250)
            ):
                center = (v, age, level, take, loss, days, limit) == (
                    20,
                    61,
                    0.5,
                    7,
                    5,
                    10,
                    10200,
                )
                for w in ("long", "review"):
                    trace, trades, _, _ = ledger.replay(
                        p,
                        index,
                        b,
                        rule,
                        period(p.days, *PERIODS[w]),
                        custom_bp=limit,
                        bracket=(take, loss, days),
                    )
                    result = summarize(trace[:, 0], trades)
                    if center:
                        base = target.loc[src, w]
                        for k in ("total", "dd", "closed", "wins", "open"):
                            np.testing.assert_allclose(
                                result[k], base[k], rtol=0, atol=1e-6
                            )
                    out.append(
                        dict(
                            source=src,
                            period=w,
                            vol=v,
                            age=age,
                            cut=level,
                            take=take,
                            loss=loss,
                            hold=days,
                            cap_bp=limit,
                            center=center,
                            **result,
                        )
                    )
        print(src, "周二压力复核", len(out), flush=True)
    data = pd.DataFrame(out)
    data.to_csv(OUT / "bracket.csv", index=False, encoding="utf-8-sig")
    stats = []
    for (src, w), a in data.groupby(["source", "period"]):
        stats.append(
            dict(
                source=src,
                period=w,
                count=len(a),
                positive=int((a.total > 0).sum()),
                win50=int(((a.total > 0) & (a.win >= 50)).sum()),
                win55=int(((a.total > 0) & (a.win >= 55)).sum()),
                ret_median=a.total.median(),
                win_median=a.win.median(),
                dd_median=a.dd.median(),
                p10=a.total.quantile(0.1),
                p90=a.total.quantile(0.9),
            )
        )
    pd.DataFrame(stats).to_csv(
        OUT / "bracket_summary.csv", index=False, encoding="utf-8-sig"
    )


def weekly(threads=8):
    """验证周五组的邻近信号与成交价上限，并保留改成其他星期的单变量结果。"""
    rule = read(OUT / "consistency.json")["paths"]["friday"]["rule"]
    if tuple(
        rule[k] for k in ("event", "role", "age", "entry", "rank", "exit", "day")
    ) != (0, 3, 3, 12, 3, 0, 5):
        raise ValueError("诊断只供周五弹性组")
    evidence()
    ref = (
        pd.read_csv(OUT / "consistent_stats.csv")
        .query("strategy=='friday'")
        .set_index(["source", "period"])
    )
    p, _ = init(END, threads)
    r5 = pd.DataFrame(p.adj).pct_change(5, fill_method=None).abs().to_numpy()
    amount = pd.DataFrame(p.amount)
    change = pd.DataFrame(p.adj).pct_change(fill_method=None)
    out = []
    for src in PRIMARY:
        a, _, idx, _ = cache(p, src)
        core = a[(a[:, 3] == 0) & ((a[:, 5] & 4) > 0) & (a[:, 4] >= 61)]
        d, j = core[:, 0], core[:, 1]
        for vol in (15, 20, 25):
            risk = np.round(change.rolling(vol).std().to_numpy()[d, j], 12)
            ranked = np.lexsort((core[:, 2], core[:, 4], j, risk, d))
            for mean in (15, 20, 25):
                ratio = (amount / amount.rolling(mean).mean().shift(1)).to_numpy()[d, j]
                for cut, quiet in product((0.6, 0.7, 0.8), (0.02, 0.03, 0.04)):
                    flags = (ratio < cut - 1e-12) & (r5[d, j] <= quiet + 1e-12)
                    book = core[ranked[flags[ranked]]]
                    for ma in (15, 20, 25):
                        gates = p.gates.copy()
                        gates[1] = (
                            p.sse
                            >= pd.Series(p.sse).rolling(ma).mean().to_numpy() - 1e-10
                        )
                        for bp in (10150, 10200, 10250):
                            center = (vol, mean, cut, quiet, ma, bp) == (
                                20,
                                20,
                                0.7,
                                0.03,
                                20,
                                10200,
                            )
                            for w in ("long", "review"):
                                trace, trades, _, _ = ledger.replay(
                                    p,
                                    idx,
                                    book,
                                    rule,
                                    period(p.days, *PERIODS[w]),
                                    custom_bp=bp,
                                    gates=gates,
                                )
                                result = summarize(trace[:, 0], trades)
                                if center:
                                    for k in ("total", "dd", "closed", "wins", "open"):
                                        np.testing.assert_allclose(
                                            result[k],
                                            ref.loc[src, w][k],
                                            rtol=0,
                                            atol=1e-6,
                                        )
                                out.append(
                                    dict(
                                        source=src,
                                        period=w,
                                        vol=vol,
                                        amount_days=mean,
                                        amount_ratio=cut,
                                        move=quiet,
                                        sse_ma=ma,
                                        cap_bp=bp,
                                        center=center,
                                        **result,
                                    )
                                )
        print(src, "周五压力复核", len(out), flush=True)
    df = pd.DataFrame(out)
    df.to_csv(OUT / "weekly.csv", index=False, encoding="utf-8-sig")
    table = []
    for (src, w), a in df.groupby(["source", "period"]):
        table.append(
            dict(
                source=src,
                period=w,
                count=len(a),
                positive=int((a.total > 0).sum()),
                win50=int(((a.total > 0) & (a.win >= 50)).sum()),
                win55=int(((a.total > 0) & (a.win >= 55)).sum()),
                ret_median=a.total.median(),
                win_median=a.win.median(),
                dd_median=a.dd.median(),
                p10=a.total.quantile(0.1),
                p90=a.total.quantile(0.9),
            )
        )
    pd.DataFrame(table).to_csv(
        OUT / "weekly_summary.csv", index=False, encoding="utf-8-sig"
    )

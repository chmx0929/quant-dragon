"""固定所有合法的次日开盘买入机会，检验卖点是否只对某条资金路径有效。

本表仅统计重叠的假设交易。每个信号日先按原排序编号，受阻不重排。
单独检验同一天存在两类可交易候选时，信号当晚的角色信息是否有区分力。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    COST,
    END,
    POOLS,
    START,
    panel,
    save,
    window,
)
from . import frontier, group, labels, portfolio, selection_risk, study
from .capture import DEST

OUT = DEST / "opportunity"
TERMS = {"p01": (6.0, np.inf, 950), "limit": (5.5, 9.5, 300)}
STAGES = ("full", "train", "screen", "review")
DRAWS = 5000


def candidates(x, rule):
    """原排序中的名次在读取次日开盘价之前固定。开盘价等于上界则放弃。"""
    low, high, gap = TERMS[rule]
    p = x.p
    ix = np.flatnonzero((x.pct > low) & (x.pct <= high))
    d, j = x.ids[ix].T
    if len(d) == 0 or (d[1:] < d[:-1]).any() or d[-1] + 1 >= len(p.days):
        raise ValueError("缺候选、日期倒序或没有下一开盘")
    frame = pd.DataFrame(
        dict(
            idx=ix,
            t=d,
            j=j,
            signal=np.asarray(p.days)[d],
            entry=np.asarray(p.days)[d + 1],
            code=np.asarray(p.codes)[j],
            signal_pct=x.pct[ix],
            wave=x.obs.rel[ix, 0],
            role=x.obs.rel[ix, 1],
            leader=(x.obs.flags[ix, 0] & group.F["observed_leader"]) != 0,
            sealed=(x.obs.flags[ix, 0] & group.F["sealed"]) != 0,
            weak=(x.obs.flags[ix, 0] & group.F["either_weak"]) != 0,
            seen=(x.obs.flow[ix, 0, 2] >= 2) | (x.obs.flow[ix, 0, 3] >= 2),
            group_n=x.obs.flow[ix, 0, 4],
            group_mean=x.obs.flow[ix, 0, 10],
        )
    )
    frame["rank"] = frame.groupby("t", sort=False).cumcount() + 1
    active = frame.signal >= START
    frame["bought"] = x.items[0][d + 1, j, 4] < gap
    if frame.duplicated(["t", "j"]).any() or (frame.weak & ~frame.seen).any():
        raise ValueError("候选重复或没有依据的走弱")
    return frame.loc[active].reset_index(drop=True)


def settle(p, t, j, cue):
    """实际持有后首个可卖开盘。先核对退市日，样本末不补造退出。"""
    e = int(t) + 1
    n = len(p.days)
    if not 0 <= e <= cue <= n:
        raise ValueError("退出信号时点不符")
    first = int(cue) + 1
    raw = p.open[e, j] * p.factor[e, j]
    if not np.isfinite(raw) or raw <= 0:
        raise ValueError("买价或因子不合法")
    for b in range(e + 1, n):
        if p.delisted[b, j]:
            return b, -100.0
        if b >= first and p.sell[b, j]:
            price = p.open[b, j] * p.factor[b, j]
            if not np.isfinite(price) or price <= 0:
                raise ValueError("卖价或因子不合法")
            return b, 100 * (price / raw * (1.0 - COST) - 1)
    return -1, np.nan


def replay(x, rule):
    """对每条未受阻机会算 48 个退出，再核对原卖点和替换卖点真实账户子集。"""
    p = x.p
    calls = candidates(x, rule)
    q = calls[calls.bought].copy().reset_index(drop=True)
    v = x if rule == "p01" else frontier.modified(x, 5.5)
    spec = (0, 0 if rule == "p01" else 25, 0)
    first = v.plan[portfolio.tests_for(v, [spec])[0, 0], p.pos[START] :]
    if not np.array_equal(calls.loc[calls["rank"] == 1, "idx"], first[first >= 0]):
        raise ValueError("收盘排名不同于原账户")
    result = {}
    for k in range(len(labels.SELLS)):
        positions = (
            settle(p, a.t, a.j, x.cue[a.idx, 0, k]) for a in q.itertuples(index=False)
        )
        exits, values = zip(*positions, strict=True)
        result["day" + str(k)] = exits
        result["r" + str(k)] = values
    q = pd.concat([q, pd.DataFrame(result)], axis=1)
    for sell in [0, 1, 6, 7, 8, 19, 39]:
        a = portfolio.single(v, (0, 0 if rule == "p01" else 25, sell), *window(p))
        fills = a.orders[a.orders.entry.ne("")].set_index("candidate")
        got = q.set_index("idx").loc[fills.index]
        leave = got["day" + str(sell)].map(lambda b: p.days[b] if b >= 0 else "")
        if (
            not np.array_equal(leave, fills.exit)
            or not (got["rank"] == 1).all()
            or not np.allclose(
                got["r" + str(sell)], fills.net * 100, equal_nan=True, atol=1e-8, rtol=0
            )
        ):
            raise ValueError(f"买入或卖出未还原 {x.source} {rule} {sell}")
        if sell == 0:
            q["filled"] = q.idx.isin(fills.index)
    q.insert(0, "source", x.source)
    q.insert(1, "rule", rule)
    counts = dict(
        source=x.source,
        rule=rule,
        signals=len(calls),
        days=calls.t.nunique(),
        accepted=len(q),
        first=int(q["rank"].eq(1).sum()),
        filled=int(q.filled.sum()),
    )
    return q, counts


def day_stats(values, first, weights):
    """有可比较样本的日期先各算均值，按 20 个市场日循环分块重抽，空日不贡献权重。"""
    if not len(values):
        return dict(days=0, daily=np.nan, lo=np.nan, hi=np.nan)
    ix = np.asarray(values.index, int) - first
    mult = weights[:, ix] + 1
    w = mult.sum(axis=1)
    take = w > 0
    distribution = (mult @ values.to_numpy())[take] / w[take]
    lo, hi = np.quantile(distribution, [0.025, 0.975])
    return dict(days=len(ix), daily=values.mean(), lo=lo, hi=hi)


def stats(p, q, weights):
    first = p.pos[START]
    comparisons = [(0, k) for k in range(len(labels.SELLS))] + [(39, 19)]
    pairs = []
    controls = []
    source, rule = q.source.iat[0], q.rule.iat[0]
    for scope, a in [("filled", q[q.filled]), ("first", q[q["rank"] == 1]), ("all", q)]:
        for stage in STAGES:
            part = subset(a, stage)
            for k, m in comparisons:
                both = part.dropna(subset=["r" + str(k), "r" + str(m)])
                base, candidate = both["r" + str(k)], both["r" + str(m)]
                diff = candidate - base
                changed = both["day" + str(k)] != both["day" + str(m)]
                early = both["day" + str(m)] < both["day" + str(k)]
                late = both["day" + str(m)] > both["day" + str(k)]
                by_day = diff.groupby(both.t).mean()
                days = (
                    day_stats(by_day, first, weights)
                    if stage == "full"
                    else dict(days=len(by_day), daily=by_day.mean())
                )
                pairs.append(
                    dict(
                        source=source,
                        rule=rule,
                        scope=scope,
                        stage=stage,
                        base=k,
                        sell=m,
                        label=labels.SELLS[m],
                        pairs=len(both),
                        unfinished=len(part) - len(both),
                        changed=int(changed.sum()),
                        earlier=int(early.sum()),
                        later=int(late.sum()),
                        early_mean=diff[early].mean(),
                        late_mean=diff[late].mean(),
                        better=int((diff > 1e-8).sum()),
                        worse=int((diff < -1e-8).sum()),
                        base_mean=base.mean(),
                        mean=candidate.mean(),
                        delta=diff.mean(),
                        base_win=(base > 1e-10).mean() * 100,
                        win=(candidate > 1e-10).mean() * 100,
                        on_change=diff[changed].mean(),
                        **days,
                    )
                )
    for tag, valid, positive in [
        ("core", q.wave >= 0, q.role > 0),
        ("sealed", q.leader, q.sealed),
        ("not_weak", q.seen, ~q.weak),
        ("positive", q.group_n >= 4, q.group_mean >= 0.01 - 1e-10),
    ]:
        for k in [0, 19]:
            r = q["r" + str(k)]
            useful = valid & r.notna()
            daily = r[useful].groupby([q.t, positive]).mean().unstack()
            daily = daily.reindex(columns=[False, True]).dropna()
            diff = daily[True] - daily[False]
            controls.append(
                dict(
                    source=source,
                    rule=rule,
                    sell=k,
                    group=tag,
                    yes=int((useful & positive & q.t.isin(daily.index)).sum()),
                    no=int((useful & ~positive & q.t.isin(daily.index)).sum()),
                    yes_mean=daily[True].mean(),
                    no_mean=daily[False].mean(),
                    **day_stats(diff, first, weights),
                )
            )
    return pairs, controls


def subset(q, stage):
    """用入场日归属阶段，跟踪到归档末日，非年度重启。"""
    if stage == "full":
        return q
    if stage == "train":
        return q.loc[q.entry < "20250101"]
    year = {"screen": "2025", "review": "2026"}[stage]
    return q.loc[q.entry.str[:4] == year]


def main():
    study.check_lock()
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    weights = selection_risk.weights(len(p.days) - p.pos[START], 20, DRAWS)
    holdings, pairs, controls, counts = [], [], [], []
    for source in POOLS:
        x = portfolio.setup(p, assets, group.registry(p, source), "standard")
        for rule in TERMS:
            q, coverage = replay(x, rule)
            print(coverage, flush=True)
            holdings.append(q)
            counts.append(coverage)
            sell, enter = stats(p, q, weights)
            pairs.extend(sell)
            controls.extend(enter)
    OUT.mkdir(exist_ok=True)
    all_events = pd.concat(holdings, ignore_index=True)
    for rule in TERMS:
        shared = all_events[all_events.rule == rule]
        by_src = [
            a[["signal", "code", "rank", "filled", "r0", "r39"]].reset_index(drop=True)
            for _, a in shared.groupby("source")
        ]
        if len(by_src) != 2 or not by_src[0].equals(by_src[1]):
            raise ValueError("两个角色库没有使用相同的固定入场与无角色退出对照")
    all_events.to_parquet(OUT / "events.parquet", index=False)
    df = pd.DataFrame(pairs)
    for rule, folder, buy in (("p01", DEST, 0), ("limit", frontier.FOLDER, 25)):
        original = pd.read_csv(folder / "same_entry.csv").query(
            "original==0 and buy==@buy"
        )
        current = df.query(
            "scope=='filled' and stage=='full' and rule==@rule and base==0"
        )
        cols = ["source", "sell"]
        a, b = (frame.sort_values(cols) for frame in (original, current))
        if not np.array_equal(a[cols], b[cols]) or not np.allclose(
            a[["n", "changed", "all_mean"]],
            b[["pairs", "changed", "delta"]],
            atol=1e-8,
            rtol=0,
        ):
            raise ValueError("固定买入子样本不一致")
    df.to_csv(OUT / "paired.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(controls).to_csv(
        OUT / "same_day.csv", index=False, encoding="utf-8-sig"
    )
    save(OUT / "checks.json", dict(coverage=counts, days=list(p.days), verified=True))


if __name__ == "__main__":
    main()

"""事后核对 5.5% 方案再增加同群强排序、避跟随弱或两者时的交易和稳健性。"""

from __future__ import annotations

from copy import copy
from itertools import product
import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    COST,
    END,
    POOLS,
    digest,
    panel,
    read,
    save,
    window,
)
from . import (
    allocation,
    conditioned,
    execution,
    explain,
    group,
    integrity,
    placebo,
    policy,
    portfolio,
    report,
    resilience,
    stress,
    study,
)

ROOT = conditioned.FOLDER
HERE = ROOT / "evidence"
SUBJECTS = ((0, 4), (12, 0), (12, 4))
N = 800


def tag(source, pool, gate, sell, slots):
    return f"cond-{source}-{pool}-{gate}-{sell}-{slots}"


def ordering(x, pool, gate, flags):
    """只在收盘排序。优先组内仍按 P01 原顺序。无足够同行时不能判强或弱。"""
    offers = allocation.lists(x, "linked")
    for d, rows in enumerate(offers):
        if gate:
            rows = [v for v in rows if not flags[v[0]] & policy.WEAK]
        if pool:
            rows.sort(key=lambda v: not bool(flags[v[0]] & policy.CONFIRMED))
        offers[d] = rows
    return offers


def signals(x):
    """从证券当时原价、因子与角色独立核验信号日广度、上涨幅度和组内强弱。"""
    logs = []
    for i, ((t, j), pct) in enumerate(zip(x.ids, x.pct, strict=True)):
        if not 5.5 < pct <= 9.5:
            continue
        w = x.obs.rel[i, 0]
        r = x.reg
        rows = explain.members(x.p, r, j, w, t)
        n = len(rows)
        positives = sum(item[2] > 1e-10 for item in rows)
        mean = np.mean([item[2] for item in rows]) if n else np.nan
        strong = n >= 4 and 5 * positives >= 3 * n and mean >= 0.01 - 1e-10
        flex, followers = explain.segment(rows, 4), explain.segment(rows, 8)
        weak = flex["weak"] or followers["weak"]
        flags = x.obs.flags[i, 0]
        if (
            strong != bool(flags & policy.CONFIRMED)
            or weak != bool(flags & policy.WEAK)
            or (w >= 0 and r.times[w] >= t)
        ):
            raise ValueError("排序或排除依据错误")
        logs.append(
            dict(
                source=x.source,
                candidate=i,
                day=x.p.days[t],
                code=x.p.codes[j],
                confirmed=x.p.days[r.times[w]] if w >= 0 else "",
                wave=w,
                n=n,
                up=positives,
                average=100 * mean,
                strong=strong,
                weak=weak,
                flex_n=flex["n"],
                followers_n=followers["n"],
                flex_members=flex["members"],
                followers_members=followers["members"],
            )
        )
    return logs


def attribute(case, q, ref):
    """相同入场保持退出不变，分别列出两边独有的交易。只对满仓单仓的闭合路径分解。"""
    key = ["entry", "code"]

    def filled(tx):
        return tx[tx.entry.ne("")].set_index(key)

    a, b = filled(q.orders), filled(ref.orders)
    shared = a.index.intersection(b.index)
    if not np.array_equal(
        a.loc[shared, "exit"], b.loc[shared, "exit"]
    ) or not np.allclose(
        a.loc[shared, "net"], b.loc[shared, "net"], equal_nan=True, rtol=0, atol=1e-10
    ):
        raise ValueError("相同入场出现不同卖点")
    detail = []
    for group_, u, v in [("added", a, b), ("removed", b, a)]:
        for item in u.loc[u.index.difference(v.index)].reset_index().itertuples():
            detail.append(
                dict(
                    case=case,
                    side=group_,
                    day=item.signal,
                    entry=item.entry,
                    code=item.code,
                    exit=item.exit,
                    net_pct=item.net * 100,
                    spent=item.spent,
                )
            )
    return dict(
        case=case,
        shared=len(shared),
        added=len(a) - len(shared),
        removed=len(b) - len(shared),
    ), detail


def books(x, assets, candidates, base, scope):
    results, changes, evidence, observations, details = [], [], [], [], []
    grid = pd.read_parquet(ROOT / (x.source + ".parquet")).set_index(
        ["pool", "gate", "sell"]
    )
    for pool, gate in SUBJECTS:
        offers = candidates[pool, gate]
        for sell, kind in [(19, "linked"), (0, "entry")]:
            spec = pool, gate, sell
            pos = portfolio.tests_for(x, [spec])[0, 0]
            if not np.array_equal(resilience.matrix(x.p, offers)[:, 0], x.plan[pos]):
                raise ValueError("候选名单第一名和限涨交叉表不一致")
            single = portfolio.single(x, spec, *scope)
            integrity.audit_ledger(x, spec, single)
            for slots in (1, 3):
                key = tag(x.source, pool, gate, sell, slots)
                q = allocation.run(x, kind, offers, slots, 1.0, *scope)
                if slots == 1 and (
                    not np.allclose(q.nav.nav, single.nav.nav, rtol=0, atol=1e-10)
                    or abs(q.metrics(key)["total"] / 100 - grid.loc[spec, "full_total"])
                    > 1e-9
                ):
                    raise ValueError("单仓轨迹与全交叉结果不同")
                q.save(HERE / key)
                summary, unique = attribute(key, q, base[sell, slots])
                changes.append(summary)
                details.extend(unique)
                records = [report.value(q, key, "full")]
                records.extend(r for r in q.sliced(key) if r["slice"] != "full")
                records.extend(
                    allocation.windows(HERE, key, x, kind, offers, slots, 1.0)
                )
                double = allocation.run(
                    x, kind, offers, slots, 1.0, *scope, cost=COST + 0.003
                )
                records.append(report.value(double, key, "double", COST + 0.003))
                results.extend(
                    dict(
                        source=x.source,
                        pool=pool,
                        gate=gate,
                        sell=sell,
                        slots=slots,
                        **r,
                    )
                    for r in records
                )
                if sell == 19:
                    tx, days = explain.examine(x.p, x, assets, q, key)
                    evidence.extend(tx)
                    observations.extend(days)
    return results, changes, evidence, observations, details


def delayed(x, candidates, scope):
    """在与主例相同的分钟区间，买、卖均按目标分钟首价重放。"""
    codes, raw = execution.decode(x.p)
    results = []
    for clock in ["open", *execution.BARS[1:-1]]:
        y = copy(x)
        y.p = copy(x.p)
        if clock != "open":
            y.p.open = execution.quote(x.p, codes, raw, clock)
            y.items = (execution.opened(x.p, x.items[0], y.p.open), *x.items[1:])
        for (pool, gate), offers in candidates.items():
            for slots, sell in product((1, 3), (0, 19)):
                key = tag(x.source, pool, gate, sell, slots)
                q = allocation.run(
                    y, "linked" if sell else "entry", offers, slots, 1.0, *scope
                )
                results.append(
                    dict(
                        source=x.source,
                        pool=pool,
                        gate=gate,
                        sell=sell,
                        slots=slots,
                        minute=clock,
                        **q.metrics(key),
                    )
                )
        del y
    return results


def perturb(x, a, scope, results):
    """保持原始波段和候选关联，只打乱各组内的角色。过滤和卖点一起重算。"""
    r = x.reg
    state = group.prices(x.p)
    no = np.zeros(len(x.p.days), bool)
    dates = results[results.minute == "open"].set_index("case")
    draws = []
    for draw in range(-1, N):
        mask = r.mask if draw < 0 else placebo.permute(r.mask, r.cols, 701219 + draw)
        flags = group.behavior(
            x.ids,
            x.obs.rel,
            r.cols,
            mask,
            r.times,
            r.invalid,
            state,
            x.p.ret,
            2,
            0.01,
        )[0]
        if not np.array_equal(
            flags[:, 0] & policy.CONFIRMED, x.obs.flags[:, 0] & policy.CONFIRMED
        ):
            raise ValueError("角色打乱不能更改固定同群的涨跌")
        weak = stress.tune_exit(x, a, (flags & policy.WEAK) != 0)[0]
        for pool, gate in ((0, 0), *SUBJECTS):
            choices = resilience.matrix(x.p, ordering(x, pool, gate, flags[:, 0]))
            for slots in (1, 3):
                score = resilience.simulate(
                    choices, x.ids, x.items[0], weak, slots, 300, *scope, no, no
                )
                case = tag(x.source, pool, gate, 19, slots)
                total = score[0] * 100
                if draw < 0:
                    if abs(dates.loc[case, "total"] - total) > 1e-7:
                        raise ValueError("随机化对照无法还原实际账户")
                draws.append(
                    dict(
                        source=x.source,
                        draw=draw,
                        pool=pool,
                        gate=gate,
                        slots=slots,
                        case=case,
                        closed=int(score[2]),
                        win=100 * score[4],
                        total=total,
                        dd=100 * score[1],
                    )
                )
    return draws


def main():
    study.check_lock()
    if read(ROOT / "checks.json")["protocol"] != digest(conditioned.PROTOCOL):
        raise ValueError("补充方法变化")
    HERE.mkdir(exist_ok=True)
    p = panel(END)
    assets = portfolio.make_inputs(p, END)
    scope = window(p)
    out = {
        k: []
        for k in (
            "accounts",
            "change_counts",
            "trades",
            "days",
            "changes",
            "signals",
            "minutes",
            "permutation",
        )
    }
    for src in POOLS:
        x = conditioned.overlay(
            portfolio.setup(p, assets, group.registry(p, src), "standard"), assets
        )
        out["signals"].extend(signals(x))
        candidates = {
            spec: ordering(x, *spec, x.obs.flags[:, 0]) for spec in ((0, 0), *SUBJECTS)
        }
        base = {
            (sell, n): allocation.run(x, kind, candidates[0, 0], n, 1.0, *scope)
            for sell, kind in [(19, "linked"), (0, "entry")]
            for n in [1, 3]
        }
        for k, rows in zip(
            list(out)[:5], books(x, assets, candidates, base, scope), strict=True
        ):
            out[k].extend(rows)
        minutes = delayed(x, candidates, scope)
        out["minutes"].extend(minutes)
        print(src, "已核对订单和分钟", len(minutes), flush=True)
        out["permutation"].extend(perturb(x, assets, scope, pd.DataFrame(minutes)))
    for k, v in out.items():
        table = pd.DataFrame(v)
        if k in ("trades", "days"):
            table.to_parquet(HERE / (k + ".parquet"), index=False)
            table = table.rename(columns=explain.TITLES)
        table.to_csv(HERE / (k + ".csv"), encoding="utf-8-sig", index=False)
    save(
        HERE / "checks.json",
        dict(verified=True, rows={k: len(v) for k, v in out.items()}),
    )
    print("附加条件复核结束", flush=True)


if __name__ == "__main__":
    main()

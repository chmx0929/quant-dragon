"""在已见全历史的条件下做对照、邻域、安慰剂和风险压力。不得改写主检验。"""

from __future__ import annotations

import argparse
from dataclasses import replace
from itertools import product
from copy import copy

import numpy as np
import pandas as pd
from numba import njit, prange

from . import account, candidates, coverage, evidence, features, grid, history, verify
from .common import (
    COST,
    END,
    OUT,
    PERIODS,
    POOLS,
    SIDE,
    TRAIN,
    SCREEN,
    panel,
    window,
    read,
    save,
)
from .rules import Rule, AXES, APPLY, MAX_PICK, MAX_SLOTS

FOLDER = OUT / "diagnostics"
SEED = 171902


def nominees():
    return {
        name: Rule(**v["rule"])
        for name, v in read(history.HIST / "nominees.json")["nominees"].items()
    }


def subjects():
    return {
        **nominees(),
        "locked": grid.locked(),
        "coverage": coverage.rules_by_year()[2026],
    }


def adjusted(z, experiment):
    return history.protected(z) if experiment == "safety" else z


def netrow(q, case, phase, cost=COST):
    m = q.metrics(case, cost=cost)
    closed = q.orders[q.orders.exit != ""]
    # 多仓账户保持该笔持有规模，收获当日把它的净利润改为零。不会重放后续规模。
    # 连续净值移除最佳日另由 metrics 的 ex_best、ex_best5 计算。
    profits = (closed.value - closed.spent).astype(float).clip(lower=0)
    m.update(
        slice=phase,
        top3_cash=float(profits.nlargest(3).sum()),
        profit_factor=float(
            profits.sum()
            / max(1e-12, (closed.spent - closed.value).clip(lower=0).sum())
        ),
    )
    return m


def ledger_tests(z, info, experiment, rule, rows, audit, short):
    p = z.p
    source = info.source
    case = f"{experiment}-{source}"
    a, b = window(p)
    book = candidates.book(z, info, rule)
    q = evidence.expose(z, info, rule, a, b, book=book)
    q.save(FOLDER / case)
    evidence.daily_names(z, info, rule, book, a, b).to_parquet(
        FOLDER / case / "names.parquet", index=False
    )
    audit[case] = {"ledger": verify.ledger(p, info, q, rule, book)}
    if short:
        audit[case]["prefix"] = [
            verify.prefix(q, short[case, d]) for d in (TRAIN, SCREEN)
        ]
    rows.append(netrow(q, case, "full"))
    rows.extend([r for r in q.sliced(case) if r["slice"] != "full"])
    stages = {
        **PERIODS,
        **{str(k): (max(PERIODS["full"][0], f"{k}0101"), min(END, f"{k}1231")) for k in range(2022, 2027)},
    }
    for phase, (left, right) in stages.items():
        if phase == "full":
            continue
        part = evidence.expose(z, info, rule, *window(p, left, right), book=book)
        rows.append(netrow(part, case, "reset-" + phase))
        if phase in ("train", "screen", "review", "short"):
            part.save(FOLDER / case / phase)
    for cost, label in ((0.0, "free"), (COST + 0.003, "double")):
        part = evidence.expose(z, info, rule, a, b, cost=cost, book=book)
        rows.append(netrow(part, case, label, cost))
    for label, opts in [
        ("cap", dict(cap_budget=True)),
        ("delay1", dict(wait=1)),
        ("delay2", dict(wait=2)),
        ("budget80", dict(budget_scale=0.8)),
        ("one-wave", dict(per_group=True)),
    ]:
        part = evidence.expose(z, info, rule, a, b, book=book, **opts)
        rows.append(netrow(part, case, label))
    for role, label in [(9, "universe"), (11, "outside")]:
        control = replace(rule, role=role)
        part = evidence.expose(z, info, control, a, b)
        rows.append(netrow(part, case, label))
        part.save(FOLDER / case / label)
        for yr, (start, end) in {
            "review": PERIODS["review"],
            "screen": PERIODS["screen"],
        }.items():
            rows.append(dict(slice=label + "-" + yr, **part.metrics(case, start, end)))


@njit(cache=True, parallel=True)
def draws(n, offsets, ids, js, seed, limit):
    """同日同池不放回，抽取排名。按天预先切片，不把次日能否成交当作抽样资格。"""
    out = np.full((n, len(offsets) - 1, limit, 2), -1, np.int32)
    for k in prange(n):
        np.random.seed(seed + k)
        for t in range(len(offsets) - 1):
            size = offsets[t + 1] - offsets[t]
            if size <= 0:
                continue
            index = np.arange(offsets[t], offsets[t + 1])
            for m in range(min(limit, size)):
                b = np.random.randint(m, size)
                i = index[b]
                index[m], index[b] = i, index[m]
                out[k, t, m, 0] = js[i]
                out[k, t, m, 1] = ids[i]
    return out


def random_order(z, info, rule, n):
    offs, ids, cols, bits, _ = candidates.sparse(
        z, info, rule.wave, rule.role, rule.age
    )
    choose = (bits & (1 << rule.entry)) > 0
    counts = np.r_[0, np.cumsum(choose)][offs]
    ids, cols = ids[choose], cols[choose]
    result = []
    for k in range(0, n, 32):
        lot = draws(min(n - k, 32), counts, ids, cols, SEED + k, MAX_PICK)
        result.append(measure(z, info, lot, [rule], ("full", "review")))
    return pd.concat(result, ignore_index=True)


def measure(
    z, info, books, orders, phases=("full", "train", "screen", "review", "short")
):
    matrix = np.array([r.order for r in orders], np.int32)
    renew = (
        np.zeros_like(z.eligible)
        if np.any(matrix[:, -1] == 23)
        else np.empty((0, 0), bool)
    )
    if len(renew):
        renew[info.ri[:, 0], info.ri[:, 1]] = True
    batches = []
    for phase in phases:
        a, b = window(z.p, *PERIODS[phase])
        arr = account.batches(
            books, matrix, z.daily, info.ri, info.paths, renew, a, b, SIDE
        )
        d = pd.DataFrame(arr, columns=account.FIELDS)
        d["win"] = d.wins / d.closed.replace(0, np.nan)
        batches.append(d.add_prefix(phase + "_"))
    return pd.concat(batches, axis=1)


def variations(z, info, rule):
    """逐轴替换，含持有至下一轮、长期持有以及全体股票对照。"""
    result = []
    ref = candidates.book(z, info, rule)
    for key, values in zip(AXES, APPLY):
        steps = (
            range(len(values))
            if values is not None
            else (
                [0, 1, 3, 5, 10, 20]
                if key == "cool"
                else sorted({1, 2, 3, 5, 8, 10, MAX_SLOTS, rule.slots})
            )
        )
        recipes = [replace(rule, **{key: v}) for v in steps]
        if key in ("entry", "rank"):
            selection = candidates.sparse(z, info, rule.wave, rule.role, rule.age)
            books = candidates.shortlist(
                np.array([(r.entry, r.rank) for r in recipes], np.int32),
                z.rank,
                info.gain,
                *selection,
            )
            v = measure(z, info, books, [rule])
        elif key in ("wave", "role", "age"):
            books = np.stack([candidates.book(z, info, r) for r in recipes])
            v = measure(z, info, books, [rule])
        else:
            v = measure(z, info, ref[None], [*recipes])
        v["axis"] = key
        v["value"] = list(steps)
        v["term"] = [str(values[i] if values is not None else i) for i in steps]
        v["original"] = [q == rule for q in recipes]
        result.append(v)
    return pd.concat(result, ignore_index=True)


def local_grid(z, info, rule):
    p = z.p
    extra = list(product((2, 3, 5), (0.015, 0.020, 0.025)))
    gates = np.column_stack([features.ret(p.market, h) <= -cut for h, cut in extra])
    # 临时数组的市场门编号从零起，保持传给账户的其他参数不变。
    temp = copy(z)
    temp.daily = (z.bars, gates, *z.daily[2:])
    flags = z.flags.copy()
    ma_list = (3, 5, 7)
    for i, n in enumerate(ma_list):
        ma = features.rolling(p.adj, n)
        mask = (p.adj > ma + 1e-10) & (features.lag(p.adj) <= features.lag(ma) + 1e-10)
        flags[mask] |= np.uint32(1 << (24 + i))
    last = candidates.latest(info.ri, *z.eligible.shape, rule.wave, rule.role)
    recipes = [
        replace(rule, market=m, gap=g, slots=slots, exit=s)
        for m, g, slots, s in product(
            range(len(extra)), (4, 8, 3, 9), (3, 5), (3, 8, 10, 11, 23, 24, 25)
        )
    ]
    records = pd.DataFrame(
        [
            dict(
                horizon=extra[v.market][0],
                decline=extra[v.market][1],
                gap=v.gap,
                slots=v.slots,
                exit=v.exit,
            )
            for v in recipes
        ]
    )
    result = []
    for lo, hi in product((41, 61, 81), (120, 160, 200)):
        selection = candidates.build_sparse(
            z.first,
            last,
            info.ri,
            lo,
            hi,
            rule.role,
            z.eligible,
            z.invalid,
            flags,
            info.paths,
            z.r1,
        )
        books = candidates.shortlist(
            np.array([(24 + i, rule.rank) for i in range(3)], np.int32),
            z.rank,
            info.gain,
            *selection,
        )
        d = measure(temp, info, books, recipes, ("full", "review", "train", "screen"))
        rows = pd.concat([records.assign(ma=m) for m in ma_list], ignore_index=True)
        result.append(pd.concat([rows, d], axis=1).assign(lo=lo, hi=hi))
    return pd.concat(result, ignore_index=True)


def prepare_short():
    trials = nominees()
    short = {}
    for date in (TRAIN, SCREEN):
        p = panel(date)
        z = features.prepare(p)
        robust = history.protected(z)
        for src in POOLS:
            info = candidates.library(p, src)
            for name, rule in trials.items():
                short[f"{name}-{src}", date] = evidence.expose(
                    robust if name == "safety" else z, info, rule, *window(p, end=date)
                )
            del info
        del z, p, robust
    return short


def main(n):
    FOLDER.mkdir(exist_ok=True)
    short = prepare_short()
    p = panel(END)
    z = features.prepare(p)
    robust = history.protected(z)
    rows = []
    audit = {}
    sensitivity = []
    neighborhood = []
    random = []
    for src in POOLS:
        info = candidates.library(p, src)
        for name, rule in subjects().items():
            current = robust if name == "safety" else z
            case = f"{name}-{src}"
            ledger_tests(
                current,
                info,
                name,
                rule,
                rows,
                audit,
                short if name in nominees() else {},
            )
            print(case, "account ok", flush=True)
            sensitivity.append(variations(current, info, rule).assign(case=case))
            random.append(random_order(current, info, rule, n).assign(case=case))
            if name in nominees():
                near = local_grid(current, info, rule)
                chosen = near.query(
                    "horizon==3 and decline==.02 and gap==3 and slots==3 and exit==11 and ma==5 and lo==61 and hi==160"
                )
                total = next(
                    u["total"]
                    for u in rows
                    if u["case"] == case and u["slice"] == "full"
                )
                if (
                    len(chosen) != 1
                    or abs(100 * chosen.full_total.iat[0] - total) > 1e-4
                ):
                    raise ValueError("局部重复项不匹配")
                neighborhood.append(near.assign(case=case))
            print(case, "stress ok", flush=True)
        del info
    pd.DataFrame(rows).to_csv(FOLDER / "metrics.csv", index=False, encoding="utf-8-sig")
    pd.concat(sensitivity, ignore_index=True).to_csv(
        FOLDER / "axes.csv", encoding="utf-8-sig", index=False
    )
    pd.concat(random, ignore_index=True).to_parquet(
        FOLDER / "random.parquet", index=False
    )
    pd.concat(neighborhood, ignore_index=True).to_parquet(
        FOLDER / "nearby.parquet", index=False
    )
    save(FOLDER / "checks.json", audit)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--n", type=int, default=400)
    main(parser.parse_args().n)

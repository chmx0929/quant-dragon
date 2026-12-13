"""事后探索买点边界。保留对照、重启、真实交易日归因和原内核独立验证。"""

from __future__ import annotations

import argparse
from copy import copy
from itertools import product

import numpy as np
import pandas as pd

from research.concept_roles.rotation.common import (
    COST,
    END,
    TRAIN,
    POOLS,
    PERIODS,
    panel,
    window,
    save,
    read,
)
from research.concept_roles.rotation.stats import Result
from . import direct, integrity, group, portfolio, policy, stress, study, report
from .capture import DEST

FOLDER = DEST / "frontier"
LABELS = {
    0: "原卖点",
    1: "加龙头未封",
    2: "加昨封今断",
    3: "加炸板",
    6: "加弹性弱",
    7: "加小弟弱",
    8: "加跟随弱",
    19: "跟随弱替代普通卖点",
    20: "持1日",
    21: "持2日",
    22: "持3日",
    39: "仅回撤和到期",
}


def tag(source, low, sell=19):
    return f"lower-{source}-{int(low * 100)}-{sell}"


def modified(x, low, high=9.5, gap=300):
    """只给原排序、第 25 项开盘约束更新突破区间。向后复用同一账户，不重算下单时点。"""
    if x.mode != "standard" or low < 3:
        raise ValueError("只有标准宽表支持放宽")
    r = copy(x)
    r.plan = x.plan.copy()
    r.confirm = x.confirm.copy()
    a = portfolio.tests_for(x, [(0, 25, 19)])[0, 0]
    r.plan[a] = stress.first(x, low, high)
    r.confirm[:, 25] = gap
    r.items = (*x.items[:3], r.plan, r.confirm, *x.items[5:])
    return r


def one(x, sell, cost=COST, dates=None):
    return portfolio.single(
        x, (0, 25, sell), *window(x.p, *(dates or PERIODS["full"])), cost=cost
    )


def check_direct(q, p, src, low, end):
    name = direct.label(src, low, end)
    original = read(direct.FOLDER / (name + ".json"))
    rows = pd.read_csv(
        direct.FOLDER / (name + ".csv"), dtype={"day": str, "signal": str, "code": str}
    )
    fills = q.orders[q.orders.entry != ""]
    closed = fills[fills.exit != ""]
    old = [(r["c"], r["d"], r["exit_signal_date"], r["x"]) for r in original["trades"]]
    new = list(
        closed[["code", "entry", "exit_signal", "exit"]].itertuples(
            index=False, name=None
        )
    )
    if old != new:
        delta = list(set(new) ^ set(old))
        raise ValueError(f"{name} 逐笔差异 {len(delta)} {delta[:4]}")
    held = {(r["c"], r["d"]) for r in original["open_positions"]}
    pending = {(r.code, r.entry) for r in fills.itertuples() if not r.exit}
    if pending != held:
        raise ValueError("期末持仓不一致")
    rel = set(zip(rows.signal, rows.code, rows.wave))
    if rel != set(zip(fills.signal, fills.code, fills.wave)):
        raise ValueError(f"{name} 有不同的同涨群")
    errs = []
    for a, b in zip(original["trades"], closed.itertuples()):
        errs.append(abs(a["exit_px"] / a["entry_px"] - 1 - (b.net + COST) / (1 - COST)))
    if max(errs, default=0) > 1e-8:
        raise ValueError("原内核复权比例不符")
    for row in closed.itertuples():
        if p.pos[row.entry] != p.pos[row.signal] + 1:
            raise ValueError("开盘日期不符")
    return dict(
        file=name,
        closed=len(closed),
        pending=len(pending),
        days=len(rows),
        max_error=max(errs, default=0),
        matched=True,
    )


def account_tables(x, low):
    y = modified(x, low)
    source = x.source
    check = []
    tables = []
    paired = []
    tests = list(LABELS) if low == 5.5 else [0, 19, 39]
    accounts = {s: one(y, s) for s in tests}
    for sell, q in accounts.items():
        ref = accounts[0]
        name = tag(source, low, sell)
        err = integrity.audit_ledger(y, (0, 25, sell), q)
        check.append(dict(case=name, ledger=err))
        q.save(FOLDER / name)
        full = report.value(q, name, "full")
        full.update(report.changes(q, ref))
        stages = [full, *[r for r in q.sliced(name) if r["slice"] != "full"]]
        for phase, (left, right) in PERIODS.items():
            if phase == "full":
                continue
            part = one(y, sell, dates=(left, right))
            stages.append(report.value(part, name, "reset-" + phase))
            if sell == 19 or (
                low == 5.5
                and source == "peer"
                and sell in (0, 8, 39)
                and phase in ("review", "short")
            ):
                part.save(FOLDER / name / phase)
        for label, cost in (("double", COST + 0.003), ("free", 0.0)):
            stages.append(report.value(one(y, sell, cost), name, label, cost))
        tables.extend(
            [
                dict(**r, source=source, low=low, sell=sell, title=LABELS[sell])
                for r in stages
            ]
        )
    if low == 5.5:
        for sell in (0, 39):
            paired += report.matched_sells(
                y, accounts[sell], (0, 25, sell), range(len(policy.SELLS))
            )
    return tables, check, paired


def prior(books, name, start, end):
    """仅从固定日期区间计算连续路径。"""
    return books[name].metrics(name, start, end)


def sensitivity(x, assets, low):
    plan = stress.first(x, low)
    v = stress.observation(x)
    dates = stress.verify_target(x, assets, v)
    common = dict(source=x.source, low=low)
    records = []
    for health in ("either", "both", "never", *stress.KINDS):
        cue = stress.tune_exit(x, assets, stress.weakness(v, health))
        records.append(dict(**common, rule=health, **stress.evaluate(x, plan, cue)))
    execute = [dict(**common, rule="limit_size", **stress.fixed_budget(x, plan, dates))]
    for shift in (1, 2):
        # 收到同一名单，整体晚一个或两个交易日才尝试开盘，不看期间趋势，不替补。
        stub = copy(x)
        stub.plan = x.plan.copy()
        stub.confirm = x.confirm.copy()
        rank = portfolio.tests_for(x, [(0, 15 if shift == 1 else 20, 19)])[0, 0]
        stub.plan[rank] = plan
        b = 15 if shift == 1 else 20
        stub.confirm[:, b] = np.where(stub.confirm[:, b] > -99999, 300, -99999)
        stub.items = (*x.items[:3], stub.plan, stub.confirm, *x.items[5:])
        q = portfolio.single(stub, (0, b, 19), *window(x.p))
        m = q.metrics("defer")
        execute.append(
            dict(
                **common,
                rule=f"delay{shift}",
                full_total=m["total"] / 100,
                full_win=m["win"] / 100,
                full_dd=m["dd"] / 100,
                full_closed=m["closed"],
            )
        )
    return records, execute


def local(x):
    z = []
    dates = {sell: (x.cue[:, 0, sell], x.cause[:, 0, sell]) for sell in (0, 8, 19, 39)}
    for low, high in product(
        [v / 10 for v in range(45, 71)], (8.5, 9.0, 9.25, 9.5, 9.75, 10.0, 10.5)
    ):
        plan = stress.first(x, low, high)
        for gap in (0, 100, 200, 250, 300, 350, 400, 500, 950):
            for sell, exit_ in dates.items():
                z.append(
                    dict(
                        low=low,
                        high=high,
                        gap=gap,
                        sell=sell,
                        source=x.source,
                        **stress.evaluate(x, plan, exit_, gap),
                    )
                )
    return z


def evaluate():
    study.check_lock()
    FOLDER.mkdir(exist_ok=True)
    p = panel(END)
    a = portfolio.make_inputs(p, END)
    rows = []
    checks = []
    pairs = []
    stressors = []
    terms = []
    detail = []
    for src in POOLS:
        reg = group.registry(p, src)
        x = portfolio.setup(p, a, reg, "standard")
        for low in (5.0, 5.5, 6.0, 6.5):
            d, c, r = account_tables(x, low)
            rows += d
            checks += c
            pairs += r
            tests, execute = sensitivity(x, a, low)
            terms += tests
            stressors += execute
        detail += local(x)
        print(src, len(checks), len(detail), flush=True)
    for name, records in (
        ("accounts", rows),
        ("risk", stressors),
        ("alternatives", terms),
    ):
        pd.DataFrame(records).to_csv(
            FOLDER / (name + ".csv"), index=False, encoding="utf-8-sig"
        )
    pd.DataFrame(detail).to_parquet(FOLDER / "local.parquet", index=False)
    df = pd.DataFrame(pairs)
    df.to_parquet(FOLDER / "same_entry.parquet", index=False)
    report.pairs_table(df).to_csv(
        FOLDER / "same_entry.csv", encoding="utf-8-sig", index=False
    )
    save(FOLDER / "checks.json", checks)


def validate():
    p = panel(END)
    records = []
    for src, low, end in (
        ("peer", 5.5, END),
        ("peer", 5.5, TRAIN),
        ("peer", 6.0, END),
        ("theme", 5.5, END),
    ):
        path = FOLDER / tag(src, low)
        q = Result.load(path if end == END else path / "train")
        records.append(check_direct(q, p, src, low, end))
        print(records[-1], flush=True)
    save(FOLDER / "direct.json", records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("run", "validate"))
    (evaluate if parser.parse_args().action == "run" else validate)()

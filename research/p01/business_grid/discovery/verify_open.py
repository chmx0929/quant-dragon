"""分片覆盖、离场复算、逐笔和逐年重选。只有完成两处核对才出榜。"""

import argparse
import gc
import json
from time import perf_counter
import numpy as np
import pandas as pd
from . import panel, tradepack, assessment, manual, metrics, sweep, recipes
from .common import init, digest, table, dump
from ..settings import COST, require

ROLL = ("walk", "walk_return")


def ratchet(daily, multiple=2.0):
    # 只用于仓位比例固定、费率对称且不影响选择的连续账户。
    change = np.sqrt((1 - multiple * COST) / (1 - COST))
    steps = (daily.buys + daily.sells).cumsum().to_numpy()
    nav = daily.nav.to_numpy() * change**steps
    started = np.flatnonzero(daily.day.astype(str).to_numpy() >= "20250101")[0]
    return nav[-1], nav[-1] / nav[started - 1]


def verify_parts(z, folder, source):
    info = json.loads((folder / "status.json").read_bytes())
    require(info["version"] == sweep.config(z, source), "分片依赖已改变")
    previous = 0
    stats = np.zeros(len(assessment.COUNTS), np.int64)
    records = []
    for meta in sorted(folder.glob("part_*.json")):
        desc = json.loads(meta.read_bytes())
        data = meta.with_suffix(".parquet")
        require(
            desc["version"] == info["version"]
            and desc["lo"] == previous
            and digest(data) == desc["sha256"],
            "分片依赖或接续异常",
        )
        previous = desc["hi"]
        require(
            desc["rows"] == (desc["hi"] - desc["lo"]) * len(z.cal) * len(recipes.GAPS),
            "维度错误",
        )
        stats += desc["totals"]
        records.append(desc)
    require(
        len(records) == info["sets"] and previous == len(z.b.selected), "覆盖有缺口"
    )
    require(
        list(stats) == [info["counts"][c] for c in assessment.COUNTS]
        and stats[-1]
        == info["total"]
        == len(z.b.selected) * len(z.cal) * len(recipes.GAPS) * len(z.b.grid),
        "合计不一致",
    )
    winners = pd.read_csv(folder / "best.csv")
    for i, obj in enumerate(assessment.OBJECTIVES):
        top = max(records, key=lambda r: r["best"][i])
        chosen = winners.loc[winners.objective == obj]
        if top["best"][i] < 0:
            require(len(chosen) == 0, "无解轴出现最优")
        else:
            at = chosen.iloc[0]
            require(
                len(chosen) == 1
                and at.flat == top["coords"][i]
                and at.sell == top["sales"][i]
                and np.isclose(at.metric, top["best"][i], rtol=1.0e-14, atol=1.0e-15),
                "分片冠军遗漏",
            )
    return info, winners


def current_series(z, rule):
    row = tradepack.selected_rows(z.b, rule.entry, rule.entry + 1)[0]
    return tradepack.next_entries(row, z.b.level, z.gate[rule.market], rule.cap)


def check_account(z, rule, h, trades):
    b = z.b
    p = b.a.p
    path = np.ones(len(h), np.float64)
    future = current_series(z, rule)
    e = future[0]
    begin = b.a.begin
    seq = 0
    amount = 1.0
    while e >= 0:
        t, j = b.events[e, :2]
        day = t + 1
        sold = b.sale[b.ids[e, rule.sell]] + begin
        end = min(b.a.stop, sold)
        tape = trades.iloc[seq]
        closed = sold < b.a.stop
        require(
            tape.entry == p.days[day]
            and tape.code == p.codes[j]
            and tape.exit == (p.days[sold] if closed else ""),
            "信号和成交断裂",
        )
        units = amount * np.sqrt(1 - COST) / p.aopen[day, j]
        path[day - begin : end - begin] = units * b.book.settled.mark[day:end, j]
        amount *= b.curves[b.ids[e, rule.sell], 0]
        if closed:
            path[end - begin :] = amount
        seq += 1
        e = future[sold - begin] if amount > 0 else -1
    diff = float(np.max(np.abs(path - h.nav.to_numpy())))
    require(
        seq == len(trades) and diff <= 1.0e-9 * max(1, path.max()),
        f"独立账户路径错误 {rule} {diff}",
    )
    return diff


def roll(byname, name):
    schedules = {}
    for y in range(2022, 2026):
        method = "return" if name == "walk_return" and y >= 2024 else "steady"
        rule = byname.get(f"{method}{y % 100:02d}")
        if rule is not None:
            schedules[y + 1] = rule
    return schedules


def performance(h, o, control):
    stat = metrics.split(h, o)
    comp = metrics.compare(stat, control.early)
    full, late = ratchet(h)
    _, baseline = ratchet(control.daily)
    comp["cost"] = late > baseline
    return dict(
        **stat,
        **{"pass_" + k: v for k, v in comp.items()},
        pass_statistics=all(comp.values()),
        double_equity=full,
        double_late=late,
        double_base=baseline,
        active=int(h.positions.sum()),
        miss=int(h.missed.sum()),
        delays=int(h.delayed.sum()),
        unclosed=int(h.positions.iat[-1]),
        overrides=int((o.clear & ~o.verified).sum()) if len(o) and "clear" in o else 0,
    )


def verify_constraint(obj, h, o, z):
    start = "20230101" if z.model else "20220104"
    f = metrics.period(h, o, start)
    base = z.control.ref
    if obj in ("dominant", "limited"):
        require(f["n"] >= 15 * (5 - int(z.model)), "最少次数错误")
        if obj == "dominant":
            require(
                f["equity"] > base["equity"]
                and f["dd"] <= base["dd"] + 1.0e-12
                and f["win"] >= base["win"] - 1.0e-12,
                "三项未达标",
            )
        else:
            require(f["dd"] <= 0.20 + 1.0e-12, "回撤超限")
    if obj == "late":
        require(
            all(metrics.compare(metrics.split(h, o), z.control.early).values()),
            "留后绝对指标复算错",
        )
    if obj == "risk24":
        require(
            metrics.period(h, o, start, "20241231")["dd"] <= 0.25 + 1.0e-12,
            "训练回撤超限",
        )


def replay(account, best, z):
    byname = {w.objective: manual.Rule.from_row(w) for w in best.itertuples()}
    definitions = {w.objective: w for w in best.itertuples()}
    schedules = {name: roll(byname, name) for name in ROLL}
    rows = []
    orders = []
    daily = []
    most = 0.0
    for name, rule in {**byname, **schedules}.items():
        h, o = account.run(rule)
        if name in byname:
            most = max(most, check_account(z, rule, h, o))
            actual = manual.objective(h, o, name, z.model, z.control)
            require(
                abs(actual - definitions[name].metric) < 1.0e-9 * max(1, actual),
                f"{name} 分数错误 {actual}",
            )
            verify_constraint(name, h, o, z)
            details = {
                **vars(rule),
                **account.rules.iloc[rule.entry].to_dict(),
                **{
                    ("stop_loss" if k == "stop" else k): v
                    for k, v in account.sells[rule.sell]._asdict().items()
                },
                "market_name": account.labels[rule.market],
                "gap_bp": recipes.GAPS[rule.cap],
                "score": actual,
            }
        else:
            details = {
                "schedule": json.dumps(
                    {y: vars(x) for y, x in rule.items()}, sort_keys=True
                )
            }
        perf = performance(h, o, z.control)
        h2, o2 = account.run(rule, cost=2 * COST)
        require(
            len(o) == len(o2)
            and abs(h2.nav.iat[-1] - perf["double_equity"]) < 1.0e-8
            and abs(metrics.period(h2, o2, "20250101")["equity"] - perf["double_late"])
            < 1.0e-8,
            "成本压力不符",
        )
        rows.append(dict(objective=name, **details, **perf))
        orders.append(o.assign(objective=name))
        daily.append(h.assign(objective=name))
    table(account.root / "report.csv", pd.DataFrame(rows))
    table(account.root / "daily.parquet", metrics.joined(daily))
    table(account.root / "orders.parquet", metrics.joined(orders))
    return most, pd.DataFrame(rows)


def check_random(account, z, count):
    rng = np.random.default_rng(440752)
    worst = 0.0
    checked = 0
    bound = 0
    for n in range(count):
        axes = [len(account.series), len(z.cal), len(recipes.GAPS), len(account.sells)]
        rule = manual.Rule(*(int(rng.integers(width)) for width in axes))
        if (
            n == 0
            and account.kind == "rules"
            and account.mode == "priority"
            and account.scope == "all"
        ):
            rule = manual.Rule(29312, 0, 0, 339)
        h, o = account.run(rule)
        worst = max(worst, check_account(z, rule, h, o))
        if len(o):
            bound += int(((o.entry.str[:4] != o.exit.str[:4]) & o.exit.ne("")).sum())
        v = assessment.evaluate(current_series(z, rule), rule.sell, z.data)[0]
        for name, score in zip(assessment.OBJECTIVES, v, strict=True):
            if score <= 0:
                continue
            result = manual.objective(h, o, name, z.model, z.control)
            require(
                abs(result - score) < 1.0e-9 * max(1, result),
                "随机复算不符 " + str(rule) + " " + name,
            )
            checked += 1
    return dict(sample=count, objectives=checked, max_error=worst, boundaries=bound)


def review(account, mode, opt):
    start = perf_counter()
    account.attach(mode, opt.pool, opt.kind)
    a = account.a
    source = sweep.query(mode, opt.pool, opt.kind)
    b = tradepack.create(a, mode, opt.pool, source)
    z = assessment.inputs(b, opt.kind in ("model", "learn", "mix"))
    info, best = verify_parts(z, account.root, source)
    loss, stats = replay(account, best, z)
    extra = check_random(account, z, opt.sample)
    report = dict(
        version=info["version"],
        total=info["total"],
        selected=len(stats),
        difference=loss,
        seconds=perf_counter() - start,
        **extra,
    )
    dump(account.root / "acceptance.json", report)
    print(mode, report, flush=True)
    print(
        stats.loc[
            stats.objective.isin(
                ["steady24", "steady25", "dominant", "limited", "full", "walk", "late"]
            ),
            [
                "objective",
                "n",
                "win",
                "equity",
                "dd",
                "late_n",
                "late_equity",
                "late_dd",
                "2025_equity",
                "2026_equity",
                "pass_statistics",
            ],
        ]
        .round(4)
        .to_string(index=False),
        flush=True,
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--pool", default="all")
    cli.add_argument("--kind", default="rules")
    cli.add_argument("--modes", nargs="+", default=["priority"])
    cli.add_argument("--sample", type=int, default=70)
    opt = cli.parse_args()
    init()
    account = manual.Account(panel.assets())
    for mode in opt.modes:
        review(account, mode, opt)
        gc.collect()


if __name__ == "__main__":
    main()

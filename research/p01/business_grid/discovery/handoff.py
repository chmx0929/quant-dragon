"""比较四个中心买点所有有序子集。空仓首选取截至当晚的第一个信号。"""

from itertools import combinations, permutations
import numpy as np
import pandas as pd

from . import bank, blend_grid as bg, cascade, gross, pilots, routes, vicinity as v
from .common import init, dump, table, digest
from ..settings import require


def signature(rules):
    return "_".join(str(r) for r in rules)


def choose(b, rules, start=0, stop=None):
    stop = stop if stop is not None else b.size[1]
    x = np.full(stop - start, -1, np.int16)
    for k in rules[::-1]:
        proposed = b.picks[k, start:stop] >= 0
        x[proposed] = int(k)
    return x


def make(b):
    members = []
    schedules = []
    for count in range(1, 5):
        for rules in permutations(v.AT, count):
            members.append(dict(priority=signature(rules), depth=count, annual=0))
            schedules.append(choose(b, rules))
    plan = pd.read_csv(cascade.root() / "plan.csv", dtype={"first": str, "last": str})
    years = plan[plan.config.eq(447)].copy()
    for size in range(1, 5):
        for include in combinations(v.AT, size):
            row = np.full(b.size[1], -1, np.int16)
            for d in years.itertuples():
                i = b.stamp(d.first)
                j = b.stamp(d.last) + 1
                candidates = [k for k in map(int, d.group.split()) if k in include]
                row[i:j] = choose(b, candidates, i, j)
            members.append(dict(priority=signature(include), depth=size, annual=1))
            schedules.append(row)
    return pd.DataFrame(members), np.stack(schedules)


def run(b, out):
    cfg, seq = make(b)
    summary = []
    for begin in range(2022, 2027):
        first = b.stamp(str(begin) + "0101") - 1 if begin != 2022 else 0
        block = bank.summarize(bank.evaluate(b, seq, first))
        for j, route in enumerate(seq):
            h, o = b.recheck(route, first)
            q = gross.measure(h, o)
            require(
                np.allclose(
                    [q[c] for c in bank.DAILY],
                    block.loc[j, bank.DAILY].to_numpy(),
                    rtol=1e-10,
                    atol=1e-10,
                ),
                "有序组合复核失败",
            )
        summary.append(
            pd.concat([cfg.reset_index(names="id"), block], axis=1).assign(begin=begin)
        )
    totals = pd.concat(summary, ignore_index=True)
    data = pd.read_csv(
        cascade.root() / "summary.csv", float_precision="round_trip"
    ).query("config==447")
    choice = totals.query("annual==1 & depth==4")
    require(
        np.allclose(data[bank.DAILY], choice[bank.DAILY], rtol=1e-10, atol=1e-10),
        "年度方案与固定模板信号不同",
    )
    table(out / "results.csv", totals)
    preset = {
        key: int(cfg[cfg.priority.eq(key) & cfg.annual.eq(0)].index[0])
        for key in ("14_567", "567_14", "14_259", "259_14", "14_259_567", "259_14_567")
    }
    results = routes.ranked(b, seq, cfg, out / "ranking", declared=preset)
    schedule = {}
    for r in results[
        results.objective.eq("combined") & results.method.isin(["rolling", "forward"])
    ].itertuples():
        locked = r.method == "forward"
        title = "锁定顺序" if locked else "年末重新选择"
        key = "ordered_" + str(r.through) + ("_fixed" if locked else "_ranked")
        route = np.load(out / "ranking/routes.npy")[r.id]
        schedule[key] = (
            title + str(r.through),
            "按年重选",
            int(r.through) + 1,
            "用上年末及更早的数据选取买点优先顺序",
            route,
        )
    for key in preset:
        idx = preset[key]
        title = "、".join(v.UNITS[int(k)] for k in key.split("_"))
        schedule["fixed_" + key] = (
            title,
            "固定顺序",
            2022,
            "按列出顺序，每晚只选首个提案",
            seq[idx],
        )
    for key in ["14_567", "14_259", "14_259_567", "14_30_259_567"]:
        title = "、".join(v.UNITS[int(k)] for k in key.split("_"))
        idx = int(cfg[cfg.priority.eq(key) & cfg.annual.eq(1)].index[0])
        schedule["variable_" + key] = (
            title,
            "年度次序",
            2022,
            "按四类入场的年度排序删掉未启用买点",
            seq[idx],
        )
    for begin in (2022, 2025):
        view = totals[totals.begin.eq(begin)]
        print(
            view[view.id.isin(preset.values())][
                ["begin", "priority", "n", "win", "equity", "dd"]
            ]
            .round(5)
            .to_string(index=False),
            flush=True,
        )
    pilots.run(b, schedule, out)
    dump(
        out / "summary.json",
        dict(
            orders=len(schedule),
            configs=len(cfg),
            independent=len(totals),
            score=digest(out / "results.csv"),
        ),
    )


def main():
    init()
    with bg.active("lagged"):
        run(bank.restore("technical"), gross.DIR / "handoff")


if __name__ == "__main__":
    main()

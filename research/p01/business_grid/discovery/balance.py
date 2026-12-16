"""方法普遍弱时替换观察期。先分段重算，保留期间的持仓和退出规则。"""

import argparse
from itertools import product
from time import perf_counter

import numpy as np
import pandas as pd

from . import (
    bank,
    nested,
    rank_choose as ch,
    rank_full as fu,
    rank_focus as rf,
    rank_nearby as near,
    rank_proof as rp,
    rank_records as rec,
    rank_train as tr,
    utility,
)
from .common import digest, dump, init, table
from ..settings import require

DIR = rf.DIR.parent / "balance"
HIGH = ("s510", "r23400")
WEAK = ("s6558", "s29238", "s5046", "s27726", "s510", "s23190", "r23400", "idle")
WHEN = ("正分四分之一", "名次")
YEARS = tuple(range(2018, 2027))
LEVELS = (0.25, 0.05, 0.10, 0.15, 0.20, 0.225, 0.275, 0.30, 0.35, 0.40, 0.45, 0.50)
DELAYS = (
    (0, 0),
    (1, 0),
    (3, 0),
    (5, 0),
    (10, 0),
    (0, 1),
    (0, 2),
    (0, 3),
    (0, 6),
    (0, 12),
)


def masks(days, calendar, delay=(0, 0), level=0.25):
    cal = calendar[calendar["update"].isin(days)].copy()
    require(
        cal["update"].iat[0] == days[0] and (cal.through <= cal["update"]).all(),
        "月历有前视",
    )
    slot = near.delayed(days, cal["update"].to_numpy(), delay)
    value = near.observed(cal.positive.to_numpy(), slot)
    choice = near.observed(cal.share.to_numpy(), slot)
    return value > level + 1e-12, choice > 0.5 + 1e-12


def prepare(q, early, calendar):
    meta, src = rec.source(early)
    require(np.array_equal(meta.plan, q.plan), "策略表变化")
    (a, b), rank, portion, before, stop, info = fu.active(q, src, calendar)
    days = src["days"]
    full, second = masks(days, calendar)
    require(
        np.array_equal(full, portion[0]) and np.array_equal(second, rank[0]), "门槛不符"
    )
    path = np.full_like(a, -1)
    path[:, before:] = np.where(second, b[:, before:], a[:, before:])
    return dict(
        path=path,
        days=days,
        calendar=calendar,
        before=before,
        stop=stop,
        info=info,
        full=np.r_[np.ones(before, bool), full],
        second=np.r_[np.zeros(before, bool), second],
        index=dict(zip(q.plan, q.index, strict=True)),
    )


def step(x, year):
    return x["before"] + max(0, x["days"].searchsorted(str(year) + "0101") - 1)


def evaluate(path, full, x, start):
    if full.ndim == 1:
        full = np.broadcast_to(full, path.shape)
    nav, n, w = tr.simulate(path, full, *x["info"], start, x["stop"])
    return bank.observe(nav, n, w, 0, x["stop"] - start)


def frame(raw):
    result = pd.DataFrame(raw, columns=bank.DAILY)
    result[["n", "w"]] = result[["n", "w"]].astype(int)
    result["win"] = result.w / result.n.replace(0, np.nan)
    return utility.annotate(result)


def combine(q, x, early):
    label = "past" if early else "recent"
    anchors = YEARS[:4] if early else YEARS[4:]
    ref = pd.read_parquet(
        nested.read(fu.DIR, "population.parquet"),
        filters=[("version", "=", 0), ("begin", "in", list(anchors))],
    )
    blocks = []
    for when, mode in zip(WHEN, ("full", "second"), strict=True):
        strong = x[mode]
        for high in HIGH:
            position = x["index"][high]
            indices = np.where(strong, x["path"][position], x["path"])
            for y in anchors:
                start = step(x, y)
                raw = evaluate(indices, x["full"], x, start)
                check = ref[(ref.plan == high) & (ref.begin == y)][bank.DAILY]
                require(
                    len(check) == 1
                    and np.allclose(raw[position], check, rtol=1e-10, atol=1e-10),
                    "不切换时未复现",
                )
                if strong[start:].all():
                    require(
                        np.allclose(raw, check, rtol=1e-10, atol=1e-10),
                        "无弱时的股票发生变化",
                    )
                a = frame(raw).assign(
                    weak=q.plan,
                    strong=high,
                    begin=y,
                    when=when,
                    strong_days=strong[start:].sum(),
                    weak_days=(~strong[start:]).sum(),
                )
                required = x["path"][:, start:]
                # 记录弱时实际能读到不同提案的天数。持有期间不使用该新提案。
                a["different"] = np.count_nonzero(
                    (required != required[position]) & ~strong[start:], axis=1
                )
                blocks.append(a)
                print(
                    label,
                    when,
                    high,
                    y,
                    len(raw),
                    int(a.different.max()),
                    round(a.combined.iat[x["index"][WEAK[0]]], 4),
                    flush=True,
                )
    return pd.concat(blocks, ignore_index=True)


def choose(q, baseline):
    # 只读前段开始至 2021 年的已见结果，不读取 2022 以后的指标。
    require(
        (baseline.begin < 2022).all() and len(baseline) == len(q) * 4, "事前结果错误"
    )
    source = baseline.sort_values(["idx", "begin"])
    require(np.array_equal(source.plan, np.repeat(q.plan, 4)), "事前编号错位")
    raw = source.combined.to_numpy().reshape(len(q), 1, 4)
    local, _, _, _ = fu.local(q, raw)
    table0 = []
    kind = q.kind.to_numpy()
    for earlier, weight, group in product(
        ("2018", "2020", "四次平均", "四次最低"),
        (0.0, 0.5, 1.0),
        ("SCR", "S", "C", "R"),
    ):
        if weight == 0:
            adjusted = raw[:, 0]
        else:
            adjusted = raw[:, 0] * (1 - weight) + weight * local[:, 0]
        z = np.where(raw[:, 0] > -1e7, adjusted, np.nan)
        if earlier == "2018":
            score = z[:, 0]
        elif earlier == "2020":
            score = z[:, 2]
        elif earlier == "四次平均":
            score = z.mean(axis=1)
        else:
            score = z.min(axis=1)
        grade = np.where(
            np.isfinite(score) & ((group == "SCR") | (kind == group)),
            np.round(score, 12),
            -np.inf,
        )
        pos = int(np.argmax(grade))
        require(np.isfinite(grade[pos]), "无样本")
        table0.append(
            dict(
                history=earlier,
                weight=weight,
                family=group,
                weak=q.plan.iat[pos],
                level=score[pos],
                ties=int((grade == grade[pos]).sum()),
                eligible=int(np.isfinite(grade).sum()),
                through="20211231",
            )
        )
    return pd.DataFrame(table0)


def test_styles(x):
    presets = []
    cache = []
    for level, delay in product(LEVELS, DELAYS):
        strong, second = masks(x["days"], x["calendar"], delay, level)
        for when, v in zip(WHEN, (strong, second), strict=True):
            if when == WHEN[1] and level != 0.25:
                continue
            presets.append(
                dict(
                    when=when,
                    level=level,
                    days=delay[0],
                    months=delay[1],
                    changes=int(np.count_nonzero(v[1:] != v[:-1])),
                )
            )
            cache.append(np.r_[np.zeros(x["before"], bool), v])
    return pd.DataFrame(presets), np.stack(cache)


def scenarios(x, anchors, weak):
    tests, gates = test_styles(x)
    template = x["path"]
    paths = np.vstack(
        [
            template[x["index"][low]]
            if low != "idle"
            else np.full(x["stop"], -1, np.int16)
            for low in weak
        ]
    )
    output = []
    u = np.tile(weak, len(gates))
    for high in HIGH:
        index = x["index"][high]
        plans = np.where(gates[:, None, :], template[index], paths[None]).reshape(
            len(u), -1
        )
        for y in anchors:
            start = step(x, y)
            result = frame(evaluate(plans, x["full"], x, start)).assign(
                strong=high, weak=u, begin=y
            )
            label = tests.iloc[np.repeat(np.arange(len(gates)), len(weak))].reset_index(
                drop=True
            )
            label["weak_days"] = np.repeat((~gates[:, start:]).sum(axis=1), len(weak))
            output.append(pd.concat([label, result], axis=1))
    return pd.concat(output, ignore_index=True)


def freeze(q):
    old = pd.read_parquet(
        nested.read(fu.DIR, "population.parquet"),
        filters=[("begin", "<", 2022), ("version", "=", 0)],
    )
    learned = choose(q, old)
    table(DIR / "prior" / "selected.csv", learned)
    dump(
        DIR / "prior" / "audit.json",
        dict(
            last=20211231,
            files={"selected.csv": digest(DIR / "prior" / "selected.csv")},
        ),
    )
    return learned


def run():
    timer = perf_counter()
    q = ch.metadata()
    radio = rp.clock()
    learned = freeze(q)
    checks = []
    samples = []
    for early in (True, False):
        x = prepare(q, early, radio)
        anchors = YEARS[:4] if early else YEARS[4:]
        samples.append(combine(q, x, early))
        weak = list(dict.fromkeys([*WEAK, *learned.weak]))
        checks.append(scenarios(x, anchors, weak))
        del x
        print("done", early, round(perf_counter() - timer, 1), flush=True)
    data = pd.concat(samples, ignore_index=True)
    stress = pd.concat(checks, ignore_index=True)
    keys = ["begin", "strong", "weak", "when"]
    group = stress[
        (stress.level == 0.25)
        & (stress.days == 0)
        & (stress.months == 0)
        & (stress.weak != "idle")
    ].set_index(keys)
    require(
        group.index.is_unique
        and np.allclose(
            data.set_index(keys).loc[group.index, bank.DAILY],
            group[bank.DAILY],
            rtol=1e-10,
            atol=1e-10,
        ),
        "扰动未复现原方案",
    )
    _, base = fu.plane(q)
    for d in (data, stress):
        for c in utility.CHOICES:
            d["delta_" + c] = d[c] - d.begin.map(base[c])
    study = learned.merge(data[data.begin >= 2022], on="weak")
    require(len(study) == len(learned) * 20, "前选漏项")
    table(DIR / "transfer.csv", study)
    table(DIR / "population.parquet", data)
    table(
        DIR / "planned.csv",
        stress[
            stress.weak.isin(WEAK)
            & stress.level.eq(0.25)
            & stress.days.eq(0)
            & stress.months.eq(0)
        ],
    )
    table(DIR / "stress.parquet", stress)
    dump(
        DIR / "audit.json",
        dict(
            settings=len(data),
            stress=len(stress),
            source=digest(DIR / "prior" / "selected.csv"),
            files={
                k: digest(DIR / k)
                for k in (
                    "population.parquet",
                    "stress.parquet",
                    "planned.csv",
                    "transfer.csv",
                )
            },
        ),
    )
    print(len(data), len(stress), round(perf_counter() - timer, 2), flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.parse_args()
    init()
    run()


if __name__ == "__main__":
    main()

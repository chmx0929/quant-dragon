"""交付用技术组合。逐笔证据、分年重定参数以及切换前的独立截断。"""

import json
from time import perf_counter
import numpy as np
import pandas as pd

from . import (
    bank,
    blend_grid as bg,
    cascade,
    gate_pairs as gp,
    gross,
    manual,
    pilots,
    recipes,
    reference,
    routes,
    truncate,
    vicinity as v,
)
from .common import init, table, dump, digest
from ..settings import require

CANDIDATES = {
    0: "均线收复",
    1: "下影承接",
    2: "超跌修复",
    3: "主营动量",
    87: "早期两年定参的四类组合",
    308: "年度超跌修复",
    299: "年度超跌修复前一成",
    312: "各买点分别选常用参数",
    313: "只用历史综合值为正的买点",
    310: "只用上年排名第一的买点",
    447: "四类买点年度排序",
}


def schedules(b, des, folder):
    all_configs = pd.read_csv(folder / "configs.csv")
    opts = routes.read(folder / "scheduled")
    cfg, assignments, membership = cascade.choices(b, des)
    require(np.array_equal(assignments, opts.assignments), "收盘调度不可复现")
    require(
        np.array_equal(assignments, np.load(folder / "choices.npy")), "子组合调度变化"
    )
    plans = {}
    for index, name in CANDIDATES.items():
        p = all_configs.iloc[index]
        text = "，".join(str(v0) for v0 in (p.window, p.method, p.priority))
        note = "固定形态" if index <= 3 else ("早期固定" if index == 87 else "年度更新")
        plans["c" + str(index)] = name, note, 2022, text, assignments[index]
    design = opts.result[
        opts.result.objective.eq("combined")
        & opts.result.method.isin(["rolling", "forward"])
    ]
    bank0 = np.load(folder / "scheduled/routes.npy")
    for row in design.itertuples():
        if row.through == 2026:
            continue
        freeze = row.method == "forward"
        slug = "locked" if freeze else "years"
        label = "年末锁定" if freeze else "重选重排方法"
        first = int(row.through) + 1
        plans[slug + str(row.through)] = (
            label + str(row.through),
            label,
            first,
            "在前一年最后收盘选择，保持头寸退出条件不变",
            bank0[row.id],
        )
    return plans


def prefix(b, folder):
    # 从每个年末向前截短股票、价格、持仓记录。年末入围的单个参数也由当时的表重算。
    cfg = routes.read(folder / "scheduled")
    rank = pd.read_csv(folder / "ranking.csv", float_precision="round_trip")
    years, cuts = gp.periods(b)
    stats = []
    details = []
    for year, end in zip(years[:-1], cuts[:-1], strict=True):
        partial = truncate.truncate(b, int(end))
        t = rank[rank.through <= year].copy()
        # 截断视图的日历没有下一年第一日。专门保留最后一天换榜的步骤。
        ids = cfg.assignments[:, :end].copy()
        reconstructed = np.full_like(ids, -1)
        active = t[t.through <= year]
        settings = cfg.config
        for r in settings.itertuples():
            seq = active[(active.window == r.window) & (active.method == r.method)]
            for y, members in seq.groupby("through"):
                if str(y + 1) > str(year + 1):
                    continue
                left = max(
                    0, int(np.searchsorted(partial.dates, str(y + 1) + "0101")) - 1
                )
                right = (
                    min(
                        int(end),
                        int(np.searchsorted(partial.dates, str(y + 2) + "0101")) - 1,
                    )
                    if y < year - 1
                    else (end - 1 if y == year - 1 else end)
                )
                if y == year:
                    left = end - 1
                part = members.sort_values(["grade", "expert"], ascending=[False, True])
                if r.priority in ("首位", "前二"):
                    part = part.iloc[: (1 if r.priority == "首位" else 2)]
                elif r.priority == "正分":
                    part = part.loc[part.grade > 0]
                elif str(r.priority).isdigit():
                    part = part.loc[part.expert.eq(int(r.priority))]
                if len(part) == 0 or right <= left:
                    continue
                z = part.id.to_numpy(int)
                tickets = partial.picks[z, left:right]
                valid = tickets >= 0
                if r.priority == "两类同票":
                    valid &= (tickets[:, None, :] == tickets[None, :, :]).sum(
                        axis=1
                    ) > 1
                ranks = np.argmax(valid, axis=0)
                reconstructed[r.Index, left:right] = np.where(
                    valid.any(axis=0), z[ranks], -1
                )
        require(np.array_equal(ids, reconstructed), "截断时年度换榜差异")
        values = bank.summarize(bank.evaluate(partial, reconstructed))
        data = cfg.trials[str(year) + "_combined"]
        require(
            np.allclose(values.combined, data, atol=1e-10, rtol=1e-11),
            "截断净值或排名变化",
        )
        stats.append(
            dict(
                year=year,
                end=partial.dates[-1],
                methods=len(ids),
                days=int(end),
                leader=int(values.combined.idxmax()),
            )
        )
        details.append(
            pd.DataFrame(
                dict(year=year, config=np.arange(len(values)), combined=values.combined)
            )
        )
        print("prefix", stats[-1], flush=True)
    table(folder / "prefix.csv", pd.DataFrame(stats))
    table(folder / "prefix_validation.parquet", pd.concat(details, ignore_index=True))


def verify(focus):
    src = pd.read_csv(gross.DIR / "fixed/controls.csv", float_precision="round_trip")
    x = pd.read_csv(focus / "comparison.csv", float_precision="round_trip")
    a = x[x.algo.eq("online")]
    require(
        np.allclose(a[bank.DAILY], src[bank.DAILY], rtol=1e-10, atol=1e-10),
        "同口径基准变化",
    )
    fields = x.algo.str.match(r"^c[0-9]+$")
    y = x.loc[fields].copy()
    y["config"] = y.algo.str[1:].astype(int)
    cmp = pd.read_csv(cascade.root() / "summary.csv", float_precision="round_trip")
    stat = y.merge(
        cmp, on=["begin", "config"], suffixes=["", "_base"], validate="one_to_one"
    )
    require(
        len(stat) == len(y)
        and np.allclose(
            stat[bank.DAILY],
            stat[[r + "_base" for r in bank.DAILY]],
            rtol=1e-10,
            atol=1e-10,
        ),
        "同策略分段结果变化",
    )
    for yr in (2022, 2025):
        print(
            x.query("begin==@yr")[["algo", "n", "win", "equity", "dd"]]
            .round(5)
            .to_string(index=False),
            flush=True,
        )


def main():
    init()
    start = perf_counter()
    folder = cascade.root()
    selection = json.loads((folder / "result.json").read_bytes())
    require(digest(folder / "ranking.csv") == selection["selection"], "参数排名改变")
    des = pd.read_csv(folder / "ranking.csv", float_precision="round_trip")
    candidates = pd.read_csv(folder / "pool.csv")
    with bg.active("lagged"):
        a = bg.sources("lagged")
        control = manual.Account(a)
        baseline = control, reference.set_control(control, "all"), recipes.GAPS
        with cascade.book(a, candidates) as (b, details):
            plans = schedules(b, des, folder)
            prefix(b, folder)
            metadata = pd.concat(
                [
                    b.book.reset_index(names="expert"),
                    details.drop(columns="index").rename(
                        columns={"name": "class_name"}
                    ),
                ],
                axis=1,
            )
            require(
                np.array_equal(metadata.template, metadata.rule)
                and set(metadata.template) == set(v.AT),
                "策略类别未对齐",
            )
            pilots.run(b, plans, gross.DIR / "focus", metadata, baseline)
            verify(gross.DIR / "focus")
            dump(
                gross.DIR / "focus/cutoff.json",
                dict(
                    selection=selection["selection"],
                    proof=digest(folder / "prefix.csv"),
                    verified=True,
                ),
            )
    print("elapsed", round(perf_counter() - start, 1), flush=True)


if __name__ == "__main__":
    main()

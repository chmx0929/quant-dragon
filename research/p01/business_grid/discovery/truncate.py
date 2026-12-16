"""按真实年末截短价格、持仓和策略信号并重跑所有切换规则。"""

import argparse
from dataclasses import replace
from types import SimpleNamespace
from time import perf_counter

import pandas as pd
import numpy as np

from . import (
    adaptive,
    allocations as al,
    bank,
    blend_grid as bg,
    gate_pairs as gp,
    gross,
    routes,
    utility,
)
from .common import table, init, digest, dump
from ..settings import require


def truncate(b, end):
    # 不保留截断后的卖出日、未发生的开盘、浮盈或回撤。末日提案仍然存在。
    require(2 <= end <= b.size[1], "截断位置超出可用区间")
    picks = np.ascontiguousarray(b.picks[:, :end])
    sold = b.sold[:, :end].copy()
    curves = b.curves[:, :end].copy()
    opening, mark = b.opening[:end].copy(), b.mark[:end].copy()
    sold[:, -1] = -1
    curves[:, -1, :] = 0
    for i, t in zip(*np.where(sold >= end), strict=True):
        j = picks[i, t]
        x = np.r_[1.0, mark[t + 1 : end, j] * (1 / opening[t + 1, j])]
        curves[i, t] = x[-1], x.min(), x.max(), (1 - x / np.maximum.accumulate(x)).max()
        sold[i, t] = end
    isolation = SimpleNamespace(
        begin=0, stop=end, p=SimpleNamespace(days=b.dates[:end].copy())
    )
    return replace(
        b,
        a=isolation,
        tags=None,
        picks=picks,
        sold=sold,
        curves=curves,
        opening=opening,
        mark=mark,
        states=b.states.iloc[:end].copy(),
    )


def validate_routes(b, name, config, actual, obj):
    require(obj.config.equals(config), "切换方案编号发生变化")
    require(
        np.array_equal(obj.assignments[:, : b.size[1]], actual),
        "重算与原逐日决策不一致",
    )
    year = str(b.dates[-1][:4])
    cols = list(utility.CHOICES)
    checked = 0
    for i in range(0, len(actual), 400):
        cut = actual[i : i + 400]
        values = bank.summarize(bank.evaluate(b, cut))
        match = obj.trials.iloc[i : i + len(cut)][[year + "_" + col for col in cols]]
        require(
            np.allclose(values[cols].to_numpy(), match.to_numpy(), rtol=0, atol=1e-9),
            "截断后组合分数变化",
        )
        checked += len(cut)
    return dict(
        algorithm=name,
        end=b.dates[-1],
        paths=checked,
        decision_days=checked * b.size[1],
        conditions=0,
    )


def pairs(b, target, style):
    # 以一个终点重算。与全区间多终点实现逐行比对每个开关、每个主策略的最优备选。
    last = int(b.dates[-1][:4])
    col = ["state", "through", "objective", "on", "off"]
    source = pd.read_parquet(
        target / ("pairs_" + style) / "rows.parquet", filters=[("through", "==", last)]
    )
    cuts = np.array([b.size[1]], dtype=np.int32)
    idx, partial = gp.boundaries(b.picks, b.sold, b.opening, b.mark, cuts)
    ids = gp.select_ids(b, style)
    n = len(ids)
    records = []
    for name in b.states:
        on, off = gp.jumps(b.states[name].to_numpy(bool), ids, b.sold)
        for first in range(0, n, 128):
            limit = min(n, first + 128)
            values = gp.all_pairs(
                first, limit, ids, on, off, cuts, b.sold, b.curves, idx, partial
            )[0]
            for i, objective in enumerate(utility.CHOICES):
                matrix = values[:, :, i]
                pick = np.argmax(matrix, axis=1)
                maxima = matrix[np.arange(len(matrix)), pick]
                ok = maxima > -1e7
                records.append(
                    pd.DataFrame(
                        dict(
                            state=name,
                            through=last,
                            objective=objective,
                            on=ids[first:limit][ok],
                            off=ids[pick[ok]],
                            value=maxima[ok],
                        )
                    )
                )
    sample = pd.concat(records, ignore_index=True)
    ref = source.sort_values(col).reset_index(drop=True)
    sample = sample.sort_values(col).reset_index(drop=True)
    require(sample[col].equals(ref[col]), "截断后双策略候选变化")
    require(np.max(np.abs(ref.value - sample.value)) <= 1e-8, "截断后组合效用变化")
    return dict(
        algorithm="pairs_" + style,
        end=b.dates[-1],
        paths=len(b.states.columns) * n * n,
        decision_days=0,
        conditions=len(source),
    )


def audit(b, root, styles):
    start = perf_counter()
    years, cuts = gp.periods(b)
    stats = []
    groups = pd.read_csv(
        root / "calendar/members.csv", dtype=str, keep_default_na=False
    )
    dynamic = routes.read(root / "dynamic")
    calendar = routes.read(root / "calendar")
    roster = np.full_like(calendar.assignments, -1)
    for year, d in zip(years[:-1], cuts[:-1], strict=True):
        c = truncate(b, int(d))
        conf, picks, names = al.decision(c, al.series(c), int(d))
        require(groups[str(year)].tolist() == names, "年末榜单与截断重跑不一致")
        # 上一年度已确定的成员逐日判断新日的收盘提案。年末当日使用新成员。
        roster[:, d - 1] = picks[:, d - 1]
        stats.append(validate_routes(c, "calendar", conf, roster[:, :d], calendar))
        if d < cuts[-1]:
            following = cuts[np.searchsorted(cuts, d) + 1]
            key = al.VOTES
            cache = {}
            for i, name in enumerate(names):
                if name not in cache:
                    selection = (
                        np.fromstring(name, dtype=np.int32, sep=" ")
                        if name
                        else np.zeros(0, np.int32)
                    )
                    cache[name] = al.resolve(b.picks[:, d:following].copy(), selection)
                roster[i, d:following] = cache[name][key.index(conf.vote.iat[i])]
        config, computed = adaptive.compute(c)
        stats.append(validate_routes(c, "dynamic", config, computed, dynamic))
        for style in styles:
            stats.append(pairs(c, root, style))
        print("cutoff", year, stats[-1], round(perf_counter() - start, 2), flush=True)
    require(np.array_equal(roster, calendar.assignments), "按年逐次生成的路由变化")
    table(root / "prefix.csv", pd.DataFrame(stats))
    dump(
        root / "prefix.json",
        dict(
            rows=len(stats),
            through=b.dates[-1],
            sha=digest(root / "prefix.csv"),
            membership=digest(root / "calendar/members.csv"),
            last_day=True,
            defined=list(styles),
        ),
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--styles", nargs="*", default=["all", "tech", "proof"])
    services = parser.parse_args()
    init()
    with bg.active("lagged"):
        b = bank.restore("menu")
        audit(b, gross.DIR / "switch/menu", services.styles)


if __name__ == "__main__":
    main()

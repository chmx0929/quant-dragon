"""逐年锁定买卖方案。独立回放所选坐标的每个训练窗和跨年持仓。"""

import json
from time import perf_counter
import numpy as np
import pandas as pd
from . import bank, blend_grid as bg, gross, pooled_pick as pp, pooled_sweep as ps
from .common import init, table, dump, digest
from ..settings import require

CHOICES = (1, 3, 5, 18)
YEARS = tuple(range(2022, 2027))


def selected():
    root = ps.directory()
    info = json.loads((root / "proof.json").read_bytes())
    for name, sha in info["hashes"].items():
        require(sha == digest(root / name), "历史决策校验失败 " + name)
    q = pd.read_csv(root / "chosen.csv", float_precision="round_trip")
    require(
        q.year.isin(YEARS).all() and len(q) == len(YEARS) * len(pp.METHODS) * pp.FORMS,
        "年度选择不完整",
    )
    spec = q[[*pp.KEYS, "sell", "setup"]].copy()
    spec["kind"] = "lagged"
    spec["template"] = q.order
    return q, spec, np.load(root / "all_sales.npy")


def utility(h, o):
    v = gross.measure(h, o)
    return float(
        np.log2(max(2.0**-32, v["equity"]))
        + 10.0 * (v["w"] - 0.5 * v["n"]) / (v["n"] + 20.0)
        - 10.0 * v["dd"]
    )


def training(b, q, scores, early):
    records = []
    seen = {}
    for i, row in q.iterrows():
        cut = pp.history(row.year, row.method)
        require(
            json.loads(row.weights) == {str(k): v for k, v in cut.items()},
            "训练权重变动",
        )
        for k in cut:
            if early != (k < 2):
                continue
            start = b.stamp("20200101") if k == 1 else 0
            stop = b.size[1] if early else b.stamp(str(2021 + k) + "0101")
            require(b.dates[stop - 1] < str(row.year) + "0101", "越过历史截止点")
            key = (row["index"], row.sell, k)
            if key not in seen:
                route = np.full(b.size[1], i, np.int32)
                # 在截面之后清除后续提案。卖出若在这天以后，账户仍然按截止日市价估值。
                route[stop:] = -1
                h, o = b.recheck(route, start, stop, True)
                observed = utility(h, o)
                seen[key] = observed
            raw = scores[key[0], k, key[1]]
            error = abs(raw - seen[key])
            require(
                error < 1.0e-8, f"不同截止日训练回放有差异 {i} {k} {raw} {seen[key]}"
            )
            records.append(
                dict(
                    id=i,
                    year=row.year,
                    key=k,
                    first=b.dates[start],
                    last=b.dates[stop - 1],
                    error=error,
                )
            )
    print("prefixes", early, len(records), len(seen), flush=True)
    return records


def decision_years(dates):
    labels = np.asarray([int(x[:4]) for x in dates], np.int32)
    labels[:-1] = labels[1:].copy()
    return labels


def proposals(picks, q, years, method, width):
    route = np.full(picks.shape[1], -1, np.int32)
    valid = q[q.method.eq(method) & q.order.le(width)]
    for year, part in valid.sort_values("order").groupby("year"):
        days = years == year
        for index in part.index:
            take = days & (route < 0) & (picks[index] >= 0)
            route[take] = index
    return route


def replay(b, q):
    folder = ps.directory()
    records = []
    daily = []
    orders = []
    program = []
    checks = []
    years = decision_years(b.dates)
    for method in pp.METHODS:
        for width in CHOICES:
            name = method + str(width)
            route = proposals(b.picks, q, years, method, width)
            program.append(route)
            key = np.where(route >= 0)[0]
            require(
                np.array_equal(q.year.to_numpy()[route[key]], years[key]),
                "跨年分配错位",
            )
            full, led = b.recheck(route, miss=True)
            for year in YEARS:
                start = max(0, b.stamp(str(year) + "0101") - 1)
                h, o = b.recheck(route, start, miss=True) if start else (full, led)
                params = dict(algo=name, begin=year, method=method, width=width)
                records.append(dict(**params, **gross.measure(h, o)))
                daily.append(h.assign(**params))
                if len(o):
                    t, j = o.t.to_numpy(int), o.j.to_numpy(int)
                    buy = o.entry.ne("").to_numpy()
                    require(not b.a.risk.all[t, j].any(), "入选前股票池未排风险")
                    require(
                        not b.a.risk.morning[t[buy] + 1, j[buy]].any(),
                        "开盘未撤受限委托",
                    )
                    require(
                        (o.signal[o.entry.ne("")] < o.entry[o.entry.ne("")]).all(),
                        "信号日成交",
                    )
                    sold = o.exit.ne("")
                    require((o.entry[sold] < o.exit[sold]).all(), "T+1 被违反")
                    orders.append(o.assign(**params))
                if year == 2026:
                    continue
                stop = b.stamp(str(year + 1) + "0101")
                past = proposals(
                    b.picks[:, : stop - 1],
                    q[q.year <= year],
                    years[: stop - 1],
                    method,
                    width,
                )
                require(
                    np.array_equal(past, route[: stop - 1]), "删除未来策略后信号改变"
                )
                short = np.full(b.size[1], -1, np.int32)
                short[: stop - 1] = past
                h0, _ = b.recheck(short, stop=stop, miss=True)
                diff = float(
                    np.abs(h0.nav.to_numpy() - full.nav.to_numpy()[:stop]).max()
                )
                require(diff < 1.0e-10, "删除未来入场后净值改变")
                checks.append(dict(algo=name, through=year, rows=stop - 1, error=diff))
    summary = pd.DataFrame(records)
    table(folder / "comparison.csv", summary)
    table(folder / "daily.parquet", pd.concat(daily, ignore_index=True))
    table(folder / "orders.parquet", pd.concat(orders, ignore_index=True))
    table(folder / "prefix.csv", pd.DataFrame(checks))
    np.save(folder / "schedules.npy", np.stack(program))
    print(summary[summary.algo.eq("综合3")].round(5).to_string(index=False), flush=True)
    return summary


def main():
    init()
    start = perf_counter()
    q, spec, scores = selected()
    history = []
    for kind in pp.KINDS:
        early = kind == "proxy"
        a = bg.sources(kind)
        with bg.active(kind):
            b = bank.create(a, spec, early)
            history.extend(training(b, q, scores, early))
            if not early:
                replay(b, q)
        del a, b
    folder = ps.directory()
    table(folder / "training.csv", pd.DataFrame(history))
    keys = [
        "training.csv",
        "prefix.csv",
        "comparison.csv",
        "daily.parquet",
        "orders.parquet",
        "schedules.npy",
        "proof.json",
    ]
    dump(
        folder / "review.json",
        dict(
            files={n: digest(folder / n) for n in keys},
            rows=len(history),
            error=max(x["error"] for x in history),
        ),
    )
    print("finished", len(history), round(perf_counter() - start, 1), flush=True)


if __name__ == "__main__":
    main()

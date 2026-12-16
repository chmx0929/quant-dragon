"""汇总全部新网格，逐年截断分别核对训练表现并从下一次开盘独立测试。"""

from itertools import product
from time import perf_counter
import gc
import json
import pandas as pd
import numpy as np
from . import (
    bank,
    blend_grid as bg,
    exits,
    gross,
    prior_features as pf,
    prior_grid as pg,
    recipes,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

FAVOR = ("pick", "gain", "hit", "safe")
MODELS = ("warm", "locked", "mix", "fund_warm", "fund_locked")
RECENT = ("lagged", "flow", *MODELS)
CATEGORIES = ("各类", "技术", "资金", "模型", "不预热模型")


def winners(a):
    root = bg.dest() / "sweeps/all"
    full = recipes.markets(a.market)[0]
    short = pf.AVAILABLE
    sell = np.flatnonzero(exits.grid().protect.eq(0))
    require(
        exits.grid().iloc[sell].reset_index(drop=True).equals(pg.restrict_grid()),
        "卖点映射没有对齐",
    )
    plans = []
    info = []
    for kind, mode in product((*bg.EARLY, *RECENT), pf.ELIGIBLE):
        dest = root / kind / mode
        check = json.loads((dest / "acceptance.json").read_bytes())
        for key, hash0 in check["sha256"].items():
            require(hash0 == digest(dest / key), "原始验收不符 " + str(dest))
        raw = json.loads((dest / "status.json").read_bytes())
        require(
            check["version"] == raw["version"]
            and raw["total"]
            == np.prod([raw[k] for k in ("entries", "markets", "caps", "exits")]),
            "网格不完整",
        )
        d = pd.read_csv(dest / "best.csv", float_precision="round_trip")
        meta = pd.read_csv(dest / "report.csv")
        meta = meta[meta.objective.isin(d.objective)]
        require(len(meta) == len(d) and meta.objective.is_unique, "原目标记录缺失")
        desc = d.merge(
            meta[["objective", "setup", "entry", "market", "sell", "cap"]],
            on=["objective", "entry", "market", "sell", "cap"],
            validate="one_to_one",
        )
        require(len(desc) == len(d), "冠军索引没有对齐")
        phase = "lagged" if kind in bg.EARLY else kind
        original = bg.entries(mode, "all", kind)
        active = bg.entries(mode, "all", phase)
        require(
            digest(original / "rules.csv") == digest(active / "rules.csv"),
            "规则表跨期不同",
        )
        for x in desc.itertuples():
            epoch = kind in bg.EARLY
            year = int(x.objective[-2:]) + 2000 - (5 if epoch else 0)
            score = x.objective[:-2]
            cap = int(x.cap)
            require(int(x.gap) == recipes.GAPS[cap], "价格限制不一致")
            market = full.index(short[x.market]) if kind == "prior" else int(x.market)
            require(full[market] == x.condition, "市场条件对应错误")
            plans.append(
                dict(
                    phase=kind,
                    mode=mode,
                    year=year,
                    objective=score,
                    metric=x.metric,
                    setup=x.setup,
                    kind=phase,
                    entry=int(x.entry),
                    market=market,
                    cap=cap,
                    sell=int(sell[x.sell]) if kind == "prior" else int(x.sell),
                )
            )
        info.append(
            dict(
                phase=kind,
                mode=mode,
                **{c: raw[c] for c in ["entries", "markets", "caps", "exits", "total"]},
                tested=raw["checks"],
                error=check["max_error"],
                manual=check["random"],
                inputs=digest(dest / "acceptance.json"),
            )
        )
    return pd.DataFrame(plans), pd.DataFrame(info)


def verify(b, q):
    review = []
    for i, x in q.iterrows():
        end = b.stamp(str(x.year + 1) + "0101")
        require(end > 0 and b.dates[end - 1][:4] == str(x.year), "错误的训练窗口")
        schedule = np.full(b.size[1], i, np.int16)
        schedule[end:] = -1
        h, o = b.recheck(schedule, stop=end, miss=True)
        stats = gross.measure(h, o)
        value = utility.scores(*[stats[k] for k in ("equity", "n", "w", "dd")])[
            FAVOR.index(x.objective)
        ]
        error = abs(x.metric - 1024 - value)
        require(error < 1e-7, f"首选训练分与逐单复核不一致 {i} {x.phase} {error}")
        review.append(
            dict(id=i, source=x.phase, cut=b.dates[end - 1], error=error, **stats)
        )
    return pd.DataFrame(review)


def proposed(picks, items, how):
    n = len(items)
    if how == "首位":
        n = 1
    elif how == "前三":
        n = min(n, 3)
    signal = np.full(picks.shape[1], -1, np.int32)
    if n:
        live = picks[items]
        for row in range(n):
            any0 = live[row] >= 0
            if how == "同票":
                any0 &= (live == live[row]).sum(axis=0) >= 2
            use = any0 & (signal < 0)
            signal[use] = items[row]
    return signal


def group(x, kinds):
    for kind in kinds:
        for mode in pf.ELIGIBLE:
            yield kind, mode, x[(x.phase == kind) & (x["mode"] == mode)]
        yield kind, "全部", x[x.phase == kind]
    if "lagged" in kinds:
        yield "合并", "全部", x[x.phase.isin(kinds)]
        yield "模型", "全部", x[x.phase.isin(MODELS)]
        yield "非模型", "全部", x[x.phase.isin(["lagged", "flow"])]
        yield (
            "预热",
            "全部",
            x[x.phase.isin(["warm", "locked", "fund_warm", "fund_locked"])],
        )
    else:
        yield "早期", "全部", x[x.phase.isin(kinds)]


def build(b, q):
    plans = []
    schedules = []
    details = []
    years = np.array([int(v[:4]) for v in b.dates])
    years[:-1] = years[1:].copy()
    for kinds in (bg.EARLY, RECENT):
        old = kinds == bg.EARLY
        situations = (
            [("提前冻结", 2022)]
            if old
            else [("固定", 2025), ("滚动", 2025), ("滚动", 2023)]
        )
        for kind, mode, g in group(q, kinds):
            groups = {
                key: v.sort_values("metric", ascending=False, kind="stable")
                for key, v in g.groupby(["year", "objective"])
            }
            for (style, start), score in product(situations, FAVOR):
                if start == 2023 and (score != "pick" or kind == "mix"):
                    continue
                methods = (
                    ("首位",) if mode != "全部" else ("首位", "前三", "所有", "同票")
                )
                for how in methods:
                    seq = np.full(len(years), -1, np.int32)
                    ident = len(plans)
                    for y in range(start, 2027):
                        train = y - 1 if style == "滚动" else start - 1
                        batch = groups[train, score]
                        require(
                            (batch.year < y).all() and len(batch),
                            "年度决策看到了未来资料",
                        )
                        use = years == y
                        ids = batch.index.to_numpy(int)
                        seq[use] = proposed(b.picks[:, use], ids, how)
                        details.append(
                            dict(
                                id=ident,
                                year=y,
                                lock=train,
                                champion=ids[0],
                                members=" ".join(map(str, ids)),
                            )
                        )
                    plans.append(
                        dict(
                            id=ident,
                            family=kind,
                            mode=mode,
                            method=style,
                            year=start,
                            target=score,
                            rule=how,
                        )
                    )
                    schedules.append(seq)
    return pd.DataFrame(plans), np.stack(schedules), pd.DataFrame(details)


def forward(b, q, folder):
    plans, schedule, details = build(b, q)
    table(folder / "decisions.csv", details)
    table(folder / "plans.csv", plans)
    np.save(folder / "signals.npy", schedule)
    scores = []
    verified = []
    trades = []
    for y in range(2022, 2027):
        keys = plans[plans.year <= y]
        start = max(0, b.stamp(str(y) + "0101") - 1)
        raw = bank.evaluate(b, schedule[keys.index], start)
        stats = bank.summarize(raw)
        decisions = keys.reset_index(drop=True)
        scores.append(pd.concat([decisions, stats], axis=1).assign(begin=y))
        for i, k in enumerate(keys.id):
            if y != keys.at[k, "year"] and (y != 2025 or k % 7 != 0):
                continue
            h, o = b.recheck(schedule[k], start, miss=True)
            gap = np.max(np.abs(h.nav.to_numpy() - raw[0][i]))
            require(
                gap < 1e-7 and int(h.sells.sum()) == stats.at[i, "n"],
                "后移重启与逐日回放不符",
            )
            verified.append(dict(id=k, begin=y, error=gap, days=len(h)))
            if len(o):
                trades.append(o.assign(id=k, begin=y))
        print("replay", y, len(keys), len(verified), flush=True)
    table(folder / "checks.csv", pd.DataFrame(verified))
    table(folder / "orders.parquet", pd.concat(trades, ignore_index=True))
    frame = pd.concat(scores, ignore_index=True)
    table(folder / "results.csv", frame)


def main():
    init()
    first = perf_counter()
    folder = gross.DIR / "blend/transfer"
    a = bg.sources("lagged")
    q, info = winners(a)
    table(folder / "grid.csv", info)
    table(folder / "selected.csv", q)
    print("selected", len(q), len(info), int(info.total.sum()), flush=True)
    before = q[q.year <= 2021].reset_index(drop=True)
    with bg.active("proxy"):
        source = bg.sources("proxy")
        book = bank.create(source, before, True)
        early = verify(book, before)
        table(folder / "past.csv", early)
        del source, book
    gc.collect()
    with bg.active("lagged"):
        b = bank.create(a, q)
        recent = verify(b, q[q.year >= 2022])
        table(folder / "recent.csv", recent)
        forward(b, q, folder)
    dump(
        folder / "complete.json",
        dict(
            checked=int(len(early) + len(recent)),
            seconds=perf_counter() - first,
            files={
                f.name: digest(f) for f in folder.iterdir() if f.name != "complete.json"
            },
        ),
    )
    print("done", round(perf_counter() - first, 1), flush=True)


if __name__ == "__main__":
    main()

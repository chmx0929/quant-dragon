"""固定每个年末实际选出的策略，小步移动阈值并按原卖点和成交次序重算。"""

from contextlib import contextmanager
from time import perf_counter
from unittest.mock import patch
import argparse

import numpy as np
import pandas as pd

from . import (
    bank,
    blend_grid as bg,
    cascade,
    exits,
    gross,
    lagged,
    links,
    manual,
    panel,
    recipes,
    vicinity as v,
)
from .common import init, table, dump, digest
from ..settings import require

TARGET = (0, 2, 3, 87, 308, 447)
AXES = {
    "涨停": list(range(-20, 21)),
    "情绪": list(range(-10, 11)),
    "开盘上限": sorted(set(range(-100, 101, 10)) | {-5, -2, -1, 1, 2, 5}),
    "当日涨幅": list(np.arange(-10, 11) / 10),
    "收盘位置": list(np.arange(-10, 11) / 100),
    "持有": [-2, -1, 1, 2],
    "止盈": [-2, -1, 1, 2],
    "止损": [-2, -1, 1, 2],
    "成交额": [-10, -0.3, -0.1, 0.1, 0.3, 1.0],
}


def inputs(a):
    rows = []
    columns = "t j amount price r1 r20 ma10 before10 r10 c_r1 c_r20 c_r5 c_ma20 touch10 location lower body up5 r3 weak mv companions participation verified".split()
    with lagged.alternate(a):
        for start, end in links.blocks(a.p):
            frame = panel.block(a, start)
            x = panel.aligned(a, frame, "priority")
            y = x[columns].copy()
            y["agree"] = frame.loc[x.index, "agree"]
            scores = recipes.ranks(x)
            for name in range(3):
                y["rank" + str(name)] = scores[:, name]
            rows.append(y)
    return pd.concat(rows, ignore_index=True)


def gates(t, z):
    k = t["rule"]
    ok = z.r1 > t["当日涨幅"]
    low = z.location > t["收盘位置"]
    if k in (14, 30):
        base = (
            (z.price >= 3)
            & (z.r1 < 9.8)
            & (z.companions > t["同伴涨幅"])
            & (z.participation >= t["同伴上涨比例"])
        )
        if k == 14:
            base &= (z.ma10 > t["本次均线偏离"]) & (z.before10 <= t["前次均线偏离"])
        else:
            base &= (z.lower >= t["下影线"]) & (z.touch10 <= t["触及偏离"])
            low = z.location >= t["收盘位置"]
    else:
        base = (z.price > 2) & (z.weak == 0) & (z.mv <= t["市值"])
        if k == 259:
            base &= (
                (z.r10 - z.r1 < t["超跌界限"])
                & (z.body >= 0)
                & (z.c_r5 >= t["概念五日"])
                & (z.c_ma20 > 0)
                & (z.agree == 1)
            )
        else:
            base &= (
                (z.r20 > t["二十日涨幅"])
                & (z.r3 > 0)
                & (z.up5 >= 2)
                & (z.c_r1 < t["概念日涨"])
                & (z.c_r20 > 0)
                & (z.verified == 1)
            )
    return base, ok, low, z.amount >= t["成交额"]


def options():
    q = [("基准", 0.0)]
    q.extend((k, float(u)) for k, rows in AXES.items() for u in rows if u != 0)
    return q


def change(base, key, delta):
    t = base.copy()
    # 当 TP/SL 为停用时不把“未使用”当作零幅度的阈值。
    if key != "基准" and not (key in ("止盈", "止损") and not t[key]):
        t[key] = round(t[key] + delta, 6)
        if key == "成交额":
            t[key] = max(0.0, t[key])
    return t


def signals(a, t, z, e):
    base, *_ = gates(t, z)
    y = z[base].sort_values(
        ["t", "rank" + str(v.SCORE[t["rule"]]), "j"], ascending=[True, False, True]
    )
    cache = {}
    out = []
    for key, d in e:
        updated = change(t, key, d)
        ref = tuple(updated[k] for k in ("当日涨幅", "收盘位置", "成交额"))
        if ref not in cache:
            _, amt, position, liquid = gates(updated, y)
            vote = y[amt & position & liquid].drop_duplicates("t")
            seq = np.full(a.stop - a.begin, -1, np.int16)
            seq[vote.t.to_numpy() - a.begin] = vote.j.to_numpy()
            cache[ref] = seq
        out.append(cache[ref])
    return np.stack(out)


@contextmanager
def library(a, params, expert_ids, e):
    ac = manual.Account(a)
    ac.attach("priority", "all", "lagged", bg.entries("priority", "all", "lagged"))
    caps = sorted(
        set(
            int(change(params.loc[k].to_dict(), key, d)["开盘上限"])
            for k in expert_ids
            for key, d in e
        )
    )
    base = inputs(a)
    masks = []
    sales = {}
    sale_rules = []
    specs = []
    candidates = []
    for k in expert_ids:
        raw = params.loc[k].dropna().to_dict()
        shape = int(raw["rule"])
        raw.setdefault("成交额", 1.0)
        selected = signals(a, raw, base, e)
        original = np.load(v.path(False) / f"orders_{shape}.npy", mmap_mode="r")[
            int(raw["index"] // 729)
        ]
        require(np.array_equal(original, selected[0]), f"细步入场复算不符 {k} {shape}")
        for n, (key, d) in enumerate(e):
            t = change(raw, key, d)
            market = (a.market.score.to_numpy() >= t["情绪"]) & (
                a.market["count"].to_numpy() >= t["涨停"]
            )
            spec = (int(t["持有"]), int(t["止盈"]), int(t["止损"]), int(t["signals"]))
            if spec not in sales:
                sales[spec] = len(sale_rules)
                h, take, stop, bits = spec
                sale_rules.append(
                    dict(
                        family="信号退出" if bits else "止盈止损",
                        hold=h,
                        trail=0,
                        take=take,
                        stop=stop,
                        signals=bits,
                        protect=0,
                        atr10=0,
                        reason=exits.describe(bits),
                    )
                )
            m = len(masks)
            masks.append(market)
            candidates.append(np.where(market, selected[n], -1))
            specs.append(
                dict(
                    kind="stress",
                    mode=v.PRIMARY[shape],
                    entry=m,
                    setup=v.UNITS[shape],
                    market=m,
                    cap=caps.index(int(t["开盘上限"])),
                    sell=sales[spec],
                    index=k,
                    variable=key,
                    step=d,
                )
            )
    del base
    sale = pd.DataFrame(sale_rules)
    q = pd.DataFrame(specs)
    ac.series = np.stack(candidates).astype(np.int16)
    ac.sells = list(sale.itertuples(index=False))
    ac.gates = np.stack(masks)
    with (
        patch.object(recipes, "GAPS", caps),
        patch.object(exits, "grid", lambda: sale),
        patch.object(bank, "load_candidates", lambda *args, **kwargs: (ac, ac.series)),
    ):
        b = bank.create(a, q)
        yield b


def routes(b, roster, experts, e, ids):
    mapping = np.array([int(d[:4]) for d in b.dates])
    days = b.size[1]
    seq = []
    info = []
    code = {key: i for i, key in enumerate(experts)}
    for tag in ids:
        block = np.full((len(e), days), -1, np.int16)
        for r in roster[roster.config.eq(tag)].itertuples():
            first = int(np.searchsorted(b.dates, str(r.first)))
            stop = int(np.searchsorted(b.dates, str(r.last))) + 1
            require(r.train <= mapping[first] and first < stop, "排名日期异常")
            for expert in map(int, r.members.split()[::-1]):
                idx = code[expert] * len(e) + np.arange(len(e))
                eligible = b.picks[idx, first:stop] >= 0
                block[:, first:stop] = np.where(
                    eligible, idx[:, None], block[:, first:stop]
                )
        seq.extend(block)
        for key, step in e:
            info.append(dict(config=tag, axis=key, change=step))
    return np.stack(seq), pd.DataFrame(info)


def run(a, targets):
    folder = cascade.root()
    out = gross.DIR / "meter"
    params = pd.read_csv(folder / "parameters.csv", float_precision="round_trip")
    roster = pd.read_csv(
        folder / "plan.csv", dtype={"members": str, "first": str, "last": str}
    )
    members = roster[roster.config.isin(targets)].members
    experts = sorted(set(int(z) for x in members for z in x.split()))
    e = options()
    tic = perf_counter()
    with library(a, params, experts, e) as b:
        proposed, tags = routes(b, roster, experts, e, targets)
        stats = []
        orders = []
        for year in range(2022, 2027):
            start = 0 if year == 2022 else b.stamp(str(year) + "0101") - 1
            result = bank.summarize(bank.evaluate(b, proposed, start))
            report = pd.concat([tags, result], axis=1).assign(begin=year)
            for i, s in enumerate(proposed):
                h, o = b.recheck(s, start, miss=True)
                measure = gross.measure(h, o)
                require(
                    np.allclose(
                        report.loc[i, bank.DAILY].to_numpy(float),
                        [measure[k] for k in bank.DAILY],
                        atol=1.0e-9,
                        rtol=1.0e-10,
                    ),
                    "单轴账户不一致",
                )
                trades = o[o.entry.ne("")]
                require(
                    not a.risk.morning[trades.t + 1, trades.j].any(),
                    "未执行早盘风险移除",
                )
                if year in (2022, 2025):
                    orders.append(
                        o[["signal", "code", "entry", "exit", "net", "reason"]].assign(
                            begin=year, id=i
                        )
                    )
            stats.append(report)
            print("step", year, len(report), round(perf_counter() - tic, 1), flush=True)
        table(out / "scenarios.csv", tags.reset_index(names="id"))
        table(out / "orders.parquet", pd.concat(orders, ignore_index=True))
        all0 = pd.concat(stats, ignore_index=True)
        center = all0.query("axis=='基准'")
        ref = pd.read_csv(folder / "summary.csv", float_precision="round_trip")
        pair = center.merge(
            ref,
            on=["config", "begin"],
            suffixes=["", "_original"],
            validate="one_to_one",
        )
        require(
            len(pair) == len(center)
            and np.allclose(
                pair[bank.DAILY],
                pair[[c + "_original" for c in bank.DAILY]],
                rtol=1.0e-10,
                atol=1.0e-10,
            ),
            "基线未对齐",
        )
        table(out / "sensitivity.csv", all0)
        guide = pd.read_csv(
            gross.DIR / "fixed/controls.csv", float_precision="round_trip"
        )
        from . import utility

        near = all0.query("axis!='基准'").copy()
        near["ahead"] = near.combined > near.begin.map(
            utility.annotate(guide).set_index("begin").combined
        )
        grouped = near.groupby(["begin", "config", "axis"])
        summary = grouped.agg(
            total=("n", "size"),
            better=("ahead", "sum"),
            mid_equity=("equity", "median"),
            mid_win=("win", "median"),
            mid_dd=("dd", "median"),
            equity_low=("equity", "min"),
            win_low=("win", "min"),
            dd_high=("dd", "max"),
        ).reset_index()
        table(out / "by_axis.csv", summary)
        dump(
            out / "audit.json",
            dict(
                checks=len(all0),
                source=digest(folder / "summary.csv"),
                result=digest(out / "sensitivity.csv"),
            ),
        )
        print(
            summary.query("begin==2025 & config==447").round(4).to_string(index=False),
            flush=True,
        )


def main():
    c = argparse.ArgumentParser()
    c.add_argument("--configs", type=int, nargs="+", default=list(TARGET))
    opt = c.parse_args()
    init()
    # 保持与分段筛选一致的 float32 比较方式，避免长序列由 numexpr 自动提升标量精度。
    with bg.active("lagged"), pd.option_context("compute.use_numexpr", False):
        run(bg.sources("lagged"), opt.configs)


if __name__ == "__main__":
    main()

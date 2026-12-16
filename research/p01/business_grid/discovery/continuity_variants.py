"""改动企业复核或主题行情后，全部重选。归属和同伴复核保持信号时点可见。"""

from time import perf_counter
from unittest.mock import patch
import argparse
import gc
import json

import numpy as np
import pandas as pd

from . import (
    allocations,
    bank,
    basket,
    blend_grid as bg,
    cohorts,
    confirm_menu as cm,
    consensus,
    continuity as ct,
    industry_test as industry,
    lagged,
    month_links as ml,
    month_shuffle,
    period_bank as pb,
    priority,
    rank_slots as slots,
    roster,
    smooth,
    universal_links as ul,
    utility,
)
from .common import init, table, dump, digest
from .. import peers
from ..settings import require

DIR = ct.DIR / "variants"
KEYS = (105, 126, 6406, 6405, 148)
NAMES = ("c105", "s510", "c6406", "c6405", "c148")


def plan(b, past, now):
    bundle = smooth.stitching(past, now)
    prefix = past[0][0].shape[1]
    dates = b.dates
    points = np.r_[0, consensus.calendar(dates, "每月", warmed=True)]
    require(len(points) == 60, "未从预热后开始")
    template = b.book.template.to_numpy()
    types = pd.factorize(b.book.setup)[0]
    enabled = roster.observer(bundle[1][1], bundle[1][2], 7, 4, 1)[:, prefix:]
    raw = {
        int(t): {480: smooth.view(bundle, prefix + (int(t) + 1 if t else 0), 480)}
        for t in points
    }
    settings = ct.layout()[3].loc[list(KEYS)]
    span = np.diff(np.r_[points, b.size[1]])
    orders = []
    records = []
    for cfg, name in zip(settings.itertuples(), NAMES, strict=True):
        require(
            cfg.gate == 4
            and cfg.criterion == "不限"
            and cfg.window == 480
            and not cfg.retain
            and cfg.cycle == "每月",
            "对照设置变化",
        )
        grades = ct.scores(raw, template, points, cfg)
        rank = ct.choose(grades, types, 0, cfg.floor, cfg.margin, False)
        orders.append(np.repeat(rank, span, axis=1))
        for i, t in enumerate(points):
            records.append(
                dict(algo=name, signal=b.dates[t], first=rank[0, i], second=rank[1, i])
            )
    return np.asarray(orders), enabled, pd.DataFrame(records), settings


def simulation(b, orders, enabled, settings, item, label):
    topics = basket.contexts(b)
    design = slots.designs().iloc[0]
    curves = []
    trades = []
    summary = []
    for i, (cfg, name) in enumerate(zip(settings.itertuples(), NAMES, strict=True)):
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            h, o = slots.verify(b, orders[i], enabled, topics, design, start, b.size[1])
            if cfg.first != 0.5:
                h["nav"] = cfg.first * h.slot_0 + (1.0 - cfg.first) * h.slot_1
            c = dict(id=item, label=label, algo=name, begin=year)
            n, w = int(h.n.iat[-1]), int(h.w.iat[-1])
            if len(o):
                ready = o[o.entry.ne("")]
                require(
                    not b.a.risk.all[o.t, o.j].any()
                    and not b.a.risk.morning[ready.t + 1, ready.j].any(),
                    "观察口径有变",
                )
                require(
                    (ready.exit.ne("")).sum() == n and (ready.net > 0).sum() == w,
                    "胜率台账不符",
                )
                trades.append(o.assign(**c))
            curves.append(h.assign(**c))
            summary.append(
                dict(
                    **c,
                    n=n,
                    w=w,
                    win=w / n if n else np.nan,
                    equity=float(h.nav.iat[-1]),
                    dd=1.0 - (h.nav / h.nav.cummax()).min(),
                    firm=int(ready.verified.sum()) if len(o) else 0,
                    entered=len(ready) if len(o) else 0,
                )
            )
    history = pd.concat(curves, ignore_index=True)
    proposals = pd.concat(trades, ignore_index=True) if trades else pd.DataFrame()
    return utility.annotate(pd.DataFrame(summary)), history, proposals


def capture(b, now, past, out, item, label, anchor):
    order, flag, ranks, settings = plan(b, past, now)
    summary, history, proposals = simulation(b, order, flag, settings, item, label)
    if item == 0:
        folder = ct.DIR / "recent"
        data = pd.read_parquet(folder / "scores.parquet").set_index(["id", "begin"])
        for row in summary.itertuples():
            key = KEYS[NAMES.index(row.algo)]
            compare = data.loc[(key, row.begin)]
            for field in bank.DAILY:
                require(
                    np.isclose(
                        getattr(row, field), compare[field], atol=1e-10, rtol=1e-10
                    ),
                    "主方案回放不符",
                )
        with np.load(folder / "schedule.npz") as ref:
            require(
                np.array_equal(order, ref["order"][settings.group])
                and np.array_equal(flag, ref["enabled"][4]),
                "切换日程不符",
            )
    for file, frame in (
        ("summary.csv", summary),
        ("orders.parquet", proposals),
        ("daily.parquet", history),
        ("members.csv", ranks),
    ):
        table(out / file, frame)
    return summary


def cross(a, q):
    p = a.p
    reg = peers.registry(p, a.waves)
    return industry.intersect(
        q.t.to_numpy(np.int32),
        q.j.to_numpy(np.int32),
        q.wave.to_numpy(),
        q.age.to_numpy(),
        a.group_class,
        p.available & p.bounded & np.isfinite(p.ret),
        p.ret,
        priority.residual(p),
        reg.cols,
        reg.times,
        reg.invalid,
    )


def variants(a, q):
    sector = a.group_class[q.t, q.j]
    market = len(a.names) - 1
    industry_id = sector + 323
    known = sector >= 0
    mask = np.ones(len(q), bool)
    changes = cross(a, q)
    both = known & (changes[:, 0] >= 1)
    qualified = a.class_gate[q.t, q.j]
    deploy = a.deploy[q.t, q.j]
    require(
        (~qualified | known).all()
        and np.isfinite(q.group_ret).all()
        and np.isfinite(q.group_up).all(),
        "行业或同群信息不完整",
    )
    topics = (
        ("概念", q.k.to_numpy()),
        ("行业", industry_id),
        ("主板等权", np.full(len(q), market, np.int16)),
    )
    other = (
        ("概念内同群", q.same_ret.to_numpy(), q.same_up.to_numpy()),
        ("全群", q.group_ret.to_numpy(), q.group_up.to_numpy()),
        ("行业内同群", changes[:, 3], changes[:, 4]),
    )
    for name, valid, indices, relations in (
        ("全体", mask, (0, 2), (0, 1)),
        ("行业有效", known, (0, 1), (0, 1)),
        ("行业有同伴", both, (0, 1), (0, 2)),
        ("原行业条件", qualified, (0, 1), (0,)),
        ("行业且排除多头", deploy, (0, 1), (0,)),
    ):
        for ix in indices:
            title, k = topics[ix]
            for h in relations:
                rel, ret, up = other[h]
                labels = q[valid].copy()
                labels["k"] = k[valid].astype(np.int16)
                labels["same_ret"] = ret[valid].astype(np.float32)
                labels["same_up"] = up[valid].astype(np.float32)
                require(
                    labels.k.ge(0).all() and np.isfinite(labels.same_ret).all(),
                    "未找到价格或同伴",
                )
                yield name + "/" + title + "/" + rel, labels


def layers(limit):
    tic = perf_counter()
    path = DIR / "layers"
    path.mkdir(exist_ok=True, parents=True)
    src = industry.DIR / "series.npz"
    require(
        digest(src)
        == json.loads((industry.DIR / "coverage.json").read_bytes())["source"],
        "行业源变化",
    )
    past = [pb.observations(True, i) for i in (1, 2, 3)]
    result = []
    with bg.active("lagged"):
        b = bank.restore("technical")
        original = b.a.concept
        a = cohorts.augment(b.a)
        for col in original:
            require(
                np.array_equal(original[col], a.concept[col][:, :323], equal_nan=True),
                "原概念价格变化",
            )
        q = ul.get()
        rules = month_shuffle.eligibility(a)
        with (
            lagged.alternate(a),
            patch.object(b.tags, "names", a.names),
            patch.object(b.tags, "index", a.levels),
        ):
            for item, (label, labels) in enumerate(variants(a, q)):
                if limit and item >= limit:
                    break
                folder = path / str(item)
                meta = folder / "audit.json"
                if meta.exists():
                    info = json.loads(meta.read_bytes())
                    require(
                        info["label"] == label
                        and all(
                            digest(folder / n) == v for n, v in info["files"].items()
                        ),
                        "旧结果有变",
                    )
                    result.append(pd.read_csv(folder / "summary.csv"))
                    continue
                now = [None] * 3
                for i in (0, 2, 1):
                    with cm.reassign(b, labels, *rules[i]) as child:
                        now[i] = allocations.series(child)
                        if i == 1:
                            summary = capture(
                                child, now, past, folder, item, label, None
                            )
                            result.append(summary)
                dump(
                    meta,
                    dict(
                        label=label,
                        rows=len(labels),
                        files={
                            f.name: digest(f)
                            for f in folder.iterdir()
                            if f.suffix in (".parquet", ".csv")
                        },
                    ),
                )
                print(
                    item,
                    label,
                    len(labels),
                    len(summary),
                    round(perf_counter() - tic, 1),
                    flush=True,
                )
                del child, labels, now
                gc.collect()
    allrows = pd.concat(result, ignore_index=True)
    table(path / "comparison.csv", allrows)
    dump(
        path / "audit.json",
        dict(cases=len(result), n=len(allrows), sha=digest(path / "comparison.csv")),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("method", choices=("layers", "denial", "all"))
    cli.add_argument("--limit", type=int, default=0)
    args = cli.parse_args()
    init()
    if args.method == "layers":
        layers(args.limit)
    else:
        with patch.object(ml, "capture", capture), patch.object(ml, "DIR", DIR):
            ml.run(args.method, args.limit)


if __name__ == "__main__":
    main()

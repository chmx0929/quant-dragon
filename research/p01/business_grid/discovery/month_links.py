"""逐项改动业务、同群与资金证据后，重算三口径观察、滚动排名、逐日持仓。"""

from dataclasses import replace
from time import perf_counter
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
    confirm_menu as cm,
    consensus as cs,
    deny_menus,
    guarded,
    lagged,
    period_bank as pb,
    rank_slots as slots,
    roster,
    smooth,
    universal_links as ul,
    utility,
)
from .common import init, table, dump, digest
from ..settings import require

DIR = guarded.DIR / "reviewed_links"


def context(path, stage, item):
    sub = path / str(stage) / str(item)
    info = json.loads((sub / "check.json").read_bytes())
    for file in ("signals.npz", "links.npy"):
        require(digest(sub / file) == info["files"][file], "候选或重排记录变动")
    with np.load(sub / "signals.npz") as data:
        return info["label"], np.load(sub / "links.npy"), dict(data)


def plan(b, past, now):
    combined = smooth.stitching(past, now)
    prefix = combined[0][0].shape[1] - b.size[1]
    dates = b.dates
    points = np.r_[0, cs.calendar(dates, "每月", warmed=True)]
    require(len(points) == 60, "缺少预热后的月末重选")
    template = b.book.template.to_numpy()
    forms = pd.factorize(b.book.setup)[0]
    opened = np.stack(
        [
            roster.observer(combined[1][1], combined[1][2], *roster.GATES[gate])[
                :, prefix:
            ]
            for _, _, gate in smooth.PRIMARY
        ]
    )
    order = np.full((len(opened), 5, b.size[1]), -1, np.int16)
    history = []
    for ind, t in enumerate(points):
        end = prefix + (int(t) + 1 if t else 0)
        spans = {w: smooth.view(combined, end, w) for w in (240, 480, 720)}
        mixed = np.stack(list(spans.values()))
        mean = mixed.mean(axis=0)
        mean[(mixed <= -1e7).any(axis=0)] = -1e8
        spans[-1] = mean
        for i, (window, basis, _) in enumerate(smooth.PRIMARY):
            v = smooth.scores(spans[window])[smooth.BASES.index(basis)]
            index = smooth.SHRINK.index(0.5)
            current = smooth.regularize(v[None], template)[index]
            best = smooth.picks(current[None], forms)[0]
            order[i, :, t:] = best[:, None]
            history.append(
                dict(item=i, signal=dates[t], first=int(best[0]), second=int(best[1]))
            )
    return order, opened, pd.DataFrame(history)


def capture(b, now, past, out, item, label, anchor):
    positions, enabled, ranks = plan(b, past, now)
    topics = basket.contexts(b)
    base = slots.designs().iloc[0]
    scores = []
    curves = []
    trades = []
    ids = smooth.layout()[-1]
    for i, key in enumerate(ids):
        for year in range(2022, 2027):
            start = max(0, b.stamp(str(year) + "0101") - 1)
            h, o = slots.verify(
                b, positions[i], enabled[i], topics, base, start, b.size[1]
            )
            c = dict(id=item, label=label, algo="s" + str(key), begin=year)
            n, w = int(h.n.iat[-1]), int(h.w.iat[-1])
            metric = dict(
                n=n,
                w=w,
                equity=float(h.nav.iat[-1]),
                dd=1 - (h.nav / h.nav.cummax()).min(),
            )
            if item == 0:
                original = anchor[(anchor.algo == c["algo"]) & (anchor.begin == year)]
                require(
                    len(original) == 1
                    and all(
                        np.isclose(original[k].iat[0], v, rtol=1e-10, atol=1e-10)
                        for k, v in metric.items()
                    ),
                    "月度重排不匹配",
                )
            ready = o[o.entry.ne("")]
            require(
                len(ready[ready.exit.ne("")]) == n and int((o.net > 0).sum()) == w,
                "胜负计数不同",
            )
            require(
                not b.a.risk.all[o.t, o.j].any()
                and not b.a.risk.morning[ready.t + 1, ready.j].any(),
                "风险复核失败",
            )
            scores.append(
                dict(
                    **c,
                    **metric,
                    win=w / n if n else np.nan,
                    firm=int(ready.verified.sum()),
                    entered=len(ready),
                )
            )
            curves.append(h.assign(**c))
            trades.append(o.assign(**c))
    result = utility.annotate(pd.DataFrame(scores))
    for f, x in [
        ("summary.csv", result),
        ("orders.parquet", pd.concat(trades, ignore_index=True)),
        ("daily.parquet", pd.concat(curves, ignore_index=True)),
        ("members.csv", ranks),
    ]:
        table(out / f, x)
    return result


def run(method, limit):
    out = DIR / method
    path = cm.folder("all") if method == "all" else deny_menus.DIR
    tic = perf_counter()
    with bg.active("lagged"):
        b = bank.restore("technical")
        a = b.a
        q = ul.get()
        (z,) = ul.read(q, False)
        close, opened = pb.exclusion(b, 2)[1]
        past = [pb.observations(True, j) for j in (1, 2, 3)]
        base = pd.read_csv(guarded.DIR / "month_review/comparison.csv")
        length = len(pd.read_csv(path / "2/coverage.csv"))
        summary = []
        with lagged.alternate(a):
            for ix in range(min(limit or length, length)):
                where = out / str(ix)
                profiles = [context(path, stage, ix) for stage in (1, 2, 3)]
                title, links, orig = profiles[1]
                require(
                    all(
                        title == name and np.array_equal(links, idx)
                        for name, idx, _ in profiles
                    ),
                    "风险口径意外改分类",
                )
                record = where / "audit.json"
                versions = [
                    digest(path / str(stage) / str(ix) / "check.json")
                    for stage in (1, 2, 3)
                ]
                if record.exists():
                    check = json.loads(record.read_bytes())
                    require(
                        check["sources"] == versions
                        and all(
                            digest(where / k) == v for k, v in check["files"].items()
                        ),
                        "月度归属资料变化",
                    )
                    summary.append(pd.read_csv(where / "summary.csv"))
                    continue
                now = [
                    allocations.series(replace(b, picks=u["picks"], sold=u["sold"]))
                    for _, _, u in profiles
                ]
                labels, _ = cm.maplabels(q, z, links)
                with cm.reassign(b, labels, close, opened) as child:
                    require(
                        np.array_equal(child.picks, orig["picks"])
                        and np.array_equal(child.sold, orig["sold"])
                        and np.array_equal(basket.contexts(child), orig["topics"]),
                        "全量重排或退出不符",
                    )
                    records = capture(child, now, past, where, ix, title, base)
                summary.append(records)
                dump(
                    record,
                    dict(
                        label=title,
                        sources=versions,
                        files={
                            k: digest(where / k)
                            for k in (
                                "summary.csv",
                                "members.csv",
                                "orders.parquet",
                                "daily.parquet",
                            )
                        },
                    ),
                )
                print(
                    ix, title, len(records), round(perf_counter() - tic, 2), flush=True
                )
                del now, labels, child, profiles
                gc.collect()
        both = pd.concat(summary, ignore_index=True)
        table(out / "comparison.csv", both)
        dump(
            out / "audit.json",
            dict(
                entries=len(both), variants=length, hash=digest(out / "comparison.csv")
            ),
        )
        print("checked", len(both), length, flush=True)


def main():
    init()
    cli = argparse.ArgumentParser()
    cli.add_argument("method", choices=("all", "denial"))
    cli.add_argument("--limit", type=int, default=0)
    opt = cli.parse_args()
    run(opt.method, opt.limit)


if __name__ == "__main__":
    main()

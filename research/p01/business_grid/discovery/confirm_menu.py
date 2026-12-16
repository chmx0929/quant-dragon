"""改变同群补充证据后，重新计算完整年度技术池的排序、观察值及实际持仓。"""

import argparse
from contextlib import contextmanager
from itertools import product
from time import perf_counter
import gc
import json
from unittest.mock import patch

import numpy as np
import pandas as pd
from numba import njit

from . import (
    alignment as al,
    bank,
    basket,
    blend_grid as bg,
    enriched,
    lagged,
    menu_cases,
    panel,
    rank_slots as slots,
    recipes,
    roster,
    rotate,
    universal_links as ul,
)
from .common import init, table, dump, digest
from ..settings import require


def folder(phase):
    if phase == "all":
        return ul.root() / "cases_reviewed"
    return ul.root() / ("cases_" + phase)


def confidence(z):
    path = ul.root() / "confidence.parquet"
    info = json.loads(path.with_suffix(".json").read_bytes())
    require(
        info["source"] == digest(ul.root() / "summary.json")
        and info["hash"] == digest(path),
        "证据版本有变",
    )
    frame = pd.read_parquet(path)
    require(len(frame) == len(z), "证据未对齐")
    return frame


def signals(z, h, r, style):
    direct = z.ranked.eq(1)
    all0 = z.k.ge(0)
    yield "原序", all0, None
    if style == "original":
        yield "同伴收入优先", all0, direct | z.sources.ge(1)
        yield "仅收双方都披露", direct & z.sources.ge(1), None
        yield "至少一位主营同伴", direct | z.sources.ge(1), None
        yield "自身主营", direct, None
        yield "同伴或去行业后强", direct | z.sources.ge(1) | z.partial.ge(0.4), None
        yield (
            "强关联和三位同伴",
            direct | (z.partial.ge(0.3) & z.same.ge(3) & z.rho2.ge(0.4)),
            None,
        )
        for k in (0.15, 0.25, 0.35, 0.45, 0.55):
            yield "行业残差下限" + str(k), direct | z.partial.ge(k), None
            yield "行业残差优先" + str(k), all0, direct | z.partial.ge(k)
        return
    positive = h.answer730.eq(2)
    denied = h.answer730.eq(3) & ~direct
    nearby = h.near.ge(3)
    fresh = r.age.to_numpy()[z.row] <= 30
    funds = h.confirmed.ge(2)
    severe = nearby & fresh & funds & z.partial.ge(0.3) & z.rho2.ge(0.45)
    for offset in (1, 5, 21):
        suffix = str(offset)
        own = direct | positive | h["listed" + suffix]
        one = own | h["support" + suffix].ge(1)
        both = own | h["support" + suffix].ge(2)
        pair = own | h["aligned" + suffix].ge(1)
        position = np.where(denied, 0, np.where(one, 2, 1))
        yield "同伴或本人优先" + suffix, all0, position
        yield (
            "本人或双同伴优先" + suffix,
            all0,
            np.where(denied, 0, np.where(both, 2, 1)),
        )
        yield "至少一方有证" + suffix, ~denied & one, None
        yield "本人或两同伴有证" + suffix, ~denied & both, None
        yield "资金证据同向" + suffix, ~denied & pair, None
        yield "特强允许例外" + suffix, ~denied & (one | severe), None
        yield "两方或特强" + suffix, ~denied & (both | severe), None
        if offset != 1:
            continue
        strong = nearby & z.partial.ge(0.25) & funds
        yield "优先本人或资金同伴", all0, np.where(denied, 0, np.where(pair, 2, 1))
        yield "否定降序", all0, ~denied
        yield (
            "否定降序无证排后",
            all0,
            (~denied).astype(int)
            * (
                1
                + one.astype(int)
                + both.astype(int)
                + own.astype(int)
                + pair.astype(int)
            ),
        )
        yield "排除否定", ~denied, None
        yield "排除否定优先本人", ~denied, own
        yield "可核公司", ~denied & own, None
        yield "可核名单才约束", ~denied & (own | h.known1.eq(0)), None
        yield "同群去行业且看资金", ~denied & (own | strong), None
        yield "需要业务或资金双重支持", ~denied & (both | strong), None
        yield "公司或同行近期正向", ~denied & (own | (one & fresh)), None
        yield "行业相关弃权", ~denied & (own | (one & z.partial.ge(0.2))), None
        yield (
            "营业额或经确认",
            direct
            | ((~denied) & (h.listed1 | (positive & h.said730.ge(1)) | h.funded.ge(1))),
            None,
        )
        yield "必须两人确证", direct | ((~denied) & both & h.confirmed.ge(1)), None
        yield "本人或同伴有主营支持", ~denied & (own | z.sources.ge(1)), None
        yield "仅企业披露", direct | positive, None
        yield "仅公司或同行披露", direct | positive | (~denied & h.filed730.ge(1)), None
        yield (
            "企业和第三方强互证",
            direct | (~denied & (h.shared1.ge(1) | (positive & h.vendors1.ge(1)))),
            None,
        )
        for cutoff in (0.1, 0.2, 0.3, 0.4):
            possible = own | (one & z.partial.ge(cutoff)) | strong
            yield f"去行业与资金复核{cutoff:g}", ~denied & possible, None


@njit(cache=True)
def choose(days, stock, style, guards, gate, values, market, mode, limits):
    blank = np.full((len(limits), market.shape[1]), -1, np.int16)
    previous = -1
    best = np.empty(len(limits), np.float32)
    for k in range(len(stock)):
        t = days[k]
        if previous != t:
            best[:] = -np.inf
            previous = t
        for i in range(len(limits)):
            row = limits[i]
            if not (
                market[row[4], t]
                and mode[k, row[5]]
                and style[k, row[0]]
                and guards[k, row[1]]
                and gate[k, row[2]]
            ):
                continue
            v = values[k, row[3]]
            if v > best[i]:
                blank[i, t] = stock[k]
                best[i] = v
    return blank


def maplabels(q, z, link):
    columns = "k same rho1 rho2 clear proof same_ret same_up own60 own20 supports sources ranked viafit".split()
    ids = np.flatnonzero(link >= 0)
    chosen = q.iloc[ids].copy()
    selected = z.iloc[link[ids]]
    changed = chosen.k.to_numpy() != selected.k.to_numpy()
    if changed.any():
        for col in columns:
            v = chosen[col].to_numpy(copy=True)
            v[changed] = selected[col].to_numpy()[changed]
            chosen[col] = v
    chosen["agree"] = chosen.supports.gt(0).astype("int8")
    require(
        chosen.k.ge(0).all() and (chosen.clear.eq(1) | chosen.ranked.eq(1)).all(),
        "证据不足的股票",
    )
    return chosen, int(changed.sum())


def picks(b, labels):
    a = b.a
    x = panel.aligned(a, labels, "priority")
    frame = labels.loc[x.index]
    guard, theme = recipes.filters(x)
    mode = np.column_stack(
        [panel.basic(frame, m) for m in ("priority", "agree", "clear", "backed")]
    )
    score = recipes.ranks(x)
    require(np.isfinite(score).all(), "排名有空值")
    t, j = x.t.to_numpy(), x.j.to_numpy()
    require(
        (t[1:] > t[:-1]).__or__((t[1:] == t[:-1]) & (j[1:] > j[:-1])).all(),
        "日内代码顺序变动",
    )
    return choose(
        t - a.begin,
        j,
        recipes.shapes(x),
        guard,
        theme,
        score,
        b.tags.gates,
        mode,
        ul.axes(b.book),
    )


@contextmanager
def reassign(b, labels, close, opened):
    t = labels.t.to_numpy()
    j = labels.j.to_numpy()
    keys = np.full_like(b.tags.theme, -1)
    keys[t, j] = labels.k.to_numpy()
    quality = np.zeros_like(b.tags.quality)
    quality[t, j] = (
        labels.ranked + 2 * labels.clear + 4 * labels.strong + 8 * labels.weak
    ).to_numpy(np.uint8)
    require(np.array_equal(labels.wave, b.tags.wave[t, j]), "归属切换改变同群")
    with patch.object(b.tags, "theme", keys), patch.object(b.tags, "quality", quality):
        with patch.object(b.a.risk, "all", b.a.risk.all | close):
            entries = picks(b, labels)
        with menu_cases.rebuilt(b, entries, close, opened) as child:
            yield child


def schedules(b):
    bundle = bank.evaluate(
        b, np.broadcast_to(np.arange(b.size[0], dtype=np.int32)[:, None], b.size)
    )
    order = np.full((3, b.size[1]), -1, np.int16)
    selected = []
    for t in roster.changes(b.dates, "每年"):
        scores = bank.summarize(bundle, last=t + 1)
        ids = roster.lineups(b.book, scores.combined, "不同买点", 3)
        require(len(ids) == 3, "可比较形态不足")
        order[:, t:] = np.asarray(ids, np.int16)[:, None]
        for r, k in enumerate(ids):
            selected.append(
                dict(signal=b.dates[t], rank=r + 1, expert=k, **scores.loc[k].to_dict())
            )
    enabled = roster.observer(bundle[1], bundle[2], 8, 5, 1)
    return order, enabled, pd.DataFrame(selected)


def accounts(b, path, label, ref):
    order, allowed, change = schedules(b)
    topics = basket.contexts(b)
    totals = []
    printed = []
    daily = []
    flags = (allowed, np.ones_like(allowed))
    design = slots.designs()
    for year in roster.FIRST:
        start = b.stamp(str(year) + "0101") - 1
        for (i, gate), (j, algo) in product(
            enumerate(flags), [(24, "r"), (0, "m"), (14, "t")]
        ):
            cfg = design.iloc[j]
            curve, tickets = slots.verify(b, order, gate, topics, cfg, start, b.size[1])
            account = algo + str(i)
            args = dict(label=label, algo=account, begin=year)
            v = curve.nav.to_numpy()
            net = np.r_[1.0, v]
            entry = tickets[tickets.entry.ne("")]
            require(
                not b.a.risk.all[entry.t, entry.j].any()
                and not b.a.risk.morning[entry.t + 1, entry.j].any(),
                "风险股票入围",
            )
            require(
                (entry.k >= 0).all() and (entry.clear | entry.verified).all(),
                "未核同群股票",
            )
            n, w = int(curve.n.iloc[-1]), int(curve.w.iloc[-1])
            dd = float((1 - net / np.maximum.accumulate(net)).max())
            totals.append(
                dict(
                    **args,
                    n=n,
                    w=w,
                    equity=v[-1],
                    dd=dd,
                    win=w / n if n else np.nan,
                    combined=np.log2(v[-1]) + 10 * (w - 0.5 * n) / (n + 20) - 10 * dd,
                )
            )
            daily.append(curve.assign(**args))
            if len(tickets):
                printed.append(tickets.assign(**args))
            if ref is not None:
                ident = {(24, 0): 24, (0, 0): 0, (0, 1): 25, (14, 0): 14, (14, 1): 39}
                if (j, i) in ident:
                    base = ref.loc[(ref.id == ident[j, i]) & (ref.begin == year)]
                    require(
                        len(base) == 1
                        and np.allclose(
                            base[bank.DAILY], [n, w, v[-1], dd], atol=1e-10, rtol=1e-10
                        ),
                        "未复现常规账户",
                    )
    for f, x in (
        ("orders.parquet", pd.concat(printed, ignore_index=True)),
        ("daily.parquet", pd.concat(daily, ignore_index=True)),
        ("ranking.csv", change),
        ("scores.csv", pd.DataFrame(totals)),
    ):
        table(path / f, x)
    np.savez_compressed(
        path / "signals.npz",
        order=order,
        active=allowed,
        picks=b.picks,
        sold=b.sold,
        topics=topics,
    )
    return totals


def run(style, scope, limit, restart):
    init()
    tic = perf_counter()
    out = folder(style) / scope
    case = enriched.CASES.index(scope) if scope in enriched.CASES else int(scope)
    with bg.active("lagged"):
        b = bank.restore("technical")
        a = b.a
        q = ul.get()
        (z,) = ul.read(q, False)
        trust = confidence(z) if style == "all" else None
        order = al.order(z)
        profile = "base" if case == 0 else f"verified/{case}"
        controls = pd.read_parquet(slots.root(profile) / "scores.parquet")
        if not case:
            close, opened = np.zeros_like(a.risk.all), np.zeros_like(a.risk.morning)
            main = b.picks
            sold = b.sold
        else:
            _, (close, opened) = next(
                x
                for x in enriched.exclusions(a, "verified")
                if x[0] == enriched.CASES[case]
            )
            with np.load(slots.source(profile) / "execution.npz") as cache:
                main = cache["picks"]
                sold = cache["sold"]
        reports = []
        all_scores = []
        with lagged.alternate(a):
            for i, (label, mask, preference) in enumerate(signals(z, trust, q, style)):
                if limit and i >= limit:
                    break
                stage = out / str(i)
                history = stage / "check.json"
                if history.exists() and not restart:
                    data = json.loads(history.read_bytes())
                    require(
                        data["label"] == label
                        and all(
                            digest(stage / k) == v for k, v in data["files"].items()
                        ),
                        "已有结果变化",
                    )
                    reports.append(data["row"])
                    all_scores.append(pd.read_csv(stage / "scores.csv").assign(id=i))
                    continue
                link = rotate.choose_links(z, order, mask, preference, len(q))
                labels, n = maplabels(q, z, link)
                with reassign(b, labels, close, opened) as current:
                    if i == 0:
                        require(n == 0 and len(labels) == len(q), "原分组发生变化")
                        require(
                            np.array_equal(current.picks, main)
                            and np.array_equal(current.sold, sold),
                            "原提案或卖点发生变化",
                        )
                    row = dict(
                        id=i,
                        label=label,
                        valid=len(labels),
                        moved=n,
                        dropped=len(q) - len(labels),
                        altered=int((current.picks != main).sum()),
                        admitted=int((current.picks >= 0).sum()),
                    )
                    summaries = accounts(
                        current, stage, label, controls if not i else None
                    )
                    all_scores.append(pd.DataFrame(summaries).assign(id=i))
                    np.save(stage / "links.npy", link)
                    dump(
                        history,
                        dict(
                            label=label,
                            row=row,
                            files={
                                p.name: digest(p)
                                for p in stage.iterdir()
                                if p.suffix in (".npz", ".parquet", ".npy", ".csv")
                            },
                        ),
                    )
                    reports.append(row)
                    print(
                        i,
                        label,
                        row["altered"],
                        row["moved"],
                        round(perf_counter() - tic, 1),
                        flush=True,
                    )
                del labels, current
                gc.collect()
    table(out / "coverage.csv", pd.DataFrame(reports))
    table(out / "comparison.csv", pd.concat(all_scores, ignore_index=True))
    dump(
        out / "audit.json",
        dict(
            scope=scope,
            series=len(reports),
            computed=sum(len(x) for x in all_scores),
            hash=digest(out / "comparison.csv"),
        ),
    )
    print("checked", len(reports), sum(len(x) for x in all_scores), flush=True)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("style", choices=("original", "all"))
    cli.add_argument("--scope", type=int, choices=range(len(enriched.CASES)), default=0)
    cli.add_argument("--limit", type=int, default=0)
    cli.add_argument("--restart", action="store_true")
    opts = cli.parse_args()
    run(opts.style, str(opts.scope), opts.limit, opts.restart)


if __name__ == "__main__":
    main()

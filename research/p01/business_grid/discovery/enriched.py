"""公告风控会改变历史机会、年度顺序、模拟观察账户和开仓。全链分别重算。"""

import argparse
from contextlib import nullcontext, ExitStack
import gc
import json
from time import perf_counter
from unittest.mock import patch
import pandas as pd
import numpy as np

from . import (
    bank,
    blend_grid as bg,
    event_checks as ec,
    exits,
    gross,
    lagged,
    links,
    panel,
    recipes,
    rolling,
    seam,
    tradepack,
    vicinity as v,
)
from .common import init, table, digest, dump
from ..settings import require

CASES = (
    "原始",
    "立案原文",
    "立案及授予及登记60天",
    "立案及授予及登记估计",
    "立案及完整年度压力",
)
KEYS = seam.KEYS
CENTER = 729**2 // 2
KINDS = {14: 0, 259: 2, 567: 3}


def folder(prefix):
    return ec.DIR / ("regrade_" + prefix)


def masks(a, prefix):
    sub = ec.DIR / ("cases_" + prefix)
    info = json.loads((sub / "cases.json").read_bytes())
    require(info["stop"] >= "20261204", "立案数据截止过早")
    m = []
    for key in ["close_seen", "open_seen"]:
        f = sub / (key + ".csv")
        require(digest(f) == info["files"][key], "立案数据变化")
        q = pd.read_csv(f, dtype=str, keep_default_na=False)
        current = np.zeros_like(a.p.available, dtype=bool)
        dates = np.asarray(a.p.days)
        for row in q.itertuples():
            if row.code not in a.p.col:
                continue
            i = dates.searchsorted(row.start)
            end = dates.searchsorted(row.end) if row.end else len(dates)
            require(i <= end, "案件倒序")
            current[i:end, a.p.col[row.code]] = True
        m.append(current)
    return m


def exclusions(a, prefix):
    legal = masks(a, prefix)
    vest = ec.load(prefix)
    for i, case in enumerate(CASES):
        if i == 0:
            yield case, (np.zeros_like(a.risk.all), np.zeros_like(a.risk.morning))
        elif i == 1:
            yield case, legal
        else:
            x, y = ec.periods(
                a.p, vest, days=365 if i == 4 else 60, both=True, uncertain=i >= 3
            )
            yield case, (x | legal[0], y | legal[1])


def select(a, b, early):
    bag = {k: [] for k in KEYS}
    with nullcontext() if early else lagged.alternate(a):
        for f, end in links.blocks(a.p):
            frame = panel.block(a, f)
            x = panel.aligned(a, frame, "priority")
            extra, more = v.additional(x, frame, False)
            score = recipes.ranks(x)
            for k in KEYS:
                picks = v.select(
                    x.t.to_numpy(),
                    x.j.to_numpy(),
                    score[:, v.SCORE[k]],
                    v.variations(x, k),
                    extra,
                    more,
                    KINDS[k],
                    f,
                    end,
                )
                bag[k].append(picks[:729].copy())
    return {k: np.column_stack(rows) for k, rows in bag.items()}


def scores(b, book, early, k, picks, baseline):
    a = b.a
    _, _, market, caps, rules = v.policies(a, k)
    r = b.tags
    mid = picks[v.MID].copy()
    mid[~market[4]] = -1
    if baseline:
        old = np.load(v.path(early) / f"orders_{k}.npy", mmap_mode="r")
        require(
            np.array_equal(picks, old[:729]) and np.array_equal(mid, b.picks[k]),
            "原信号未复现",
        )
    present = np.flatnonzero(mid >= 0)
    ci = r.theme[a.begin + present, mid[present]]
    require((ci >= 0).all(), "遗漏概念")
    names = np.full(len(mid), -1, np.int16)
    names[present] = ci
    rng = np.random.default_rng(7816 + k)
    result = []
    with (
        patch.object(recipes, "GAPS", caps),
        patch.object(r, "gates", market),
        patch.object(r, "series", picks),
        patch.object(r, "sells", list(rules.itertuples(index=False))),
    ):
        ev, level, mapping, _ = tradepack.pack(
            a, book.quotes, picks, r.theme, r.wave, "all"
        )
        values, leave, ix = exits.trade_book(a, book, ev, rules, side=1.0)
        chosen = mapping[np.arange(picks.shape[1]), picks]
        require((chosen[picks < 0] < 0).all(), "空信号与股票末列混淆")
        for label, (begin, stop) in v.slices(b).items():
            if label.startswith("since"):
                continue
            raw = v.walk(
                chosen,
                level,
                market,
                values,
                leave,
                ix,
                ev,
                b.opening,
                b.mark,
                a.begin,
                a.stop,
                begin,
                stop,
            )
            require(len(raw) == 729**2 and np.isfinite(raw).all(), "参数展开缺失")
            tests = np.unique(
                [CENTER, np.argmax(raw[:, 4]), *rng.integers(len(raw), size=3)]
            )
            for j in tests:
                h, o = gross.exact(
                    r,
                    v.rule(j),
                    begin=begin + a.begin,
                    end=stop + a.begin,
                    keep_misses=True,
                )
                m = gross.measure(h, o)
                require(
                    np.allclose(
                        raw[j, :4], [m[f] for f in bank.DAILY], rtol=1e-10, atol=1e-10
                    ),
                    "公告附加约束重算不符",
                )
            z = raw[:, 4]
            if baseline:
                prev = pd.read_parquet(
                    v.path(early) / str(k) / (label + ".parquet"), columns=["combined"]
                )
                require(
                    np.allclose(prev.combined, z, rtol=1e-9, atol=1e-9),
                    "原全集联合扰动未复现",
                )
            g = rolling.grades(np.where(z > -1e7, z, -10.0))
            result.append(
                dict(
                    expert=k,
                    split=label,
                    last=b.dates[stop - 1],
                    grade=g,
                    n=raw[CENTER, 0],
                    w=raw[CENTER, 1],
                    equity=raw[CENTER, 2],
                    dd=raw[CENTER, 3],
                    paths=len(z),
                    checks=len(tests),
                )
            )
    return result, mid, names


def build(prefix, early, smoke=False):
    init()
    t0 = perf_counter()
    out = folder(prefix) / ("past" if early else "recent")
    out.mkdir(exist_ok=True, parents=True)
    with bg.active("proxy" if early else "lagged"):
        b = bank.restore("early_menu" if early else "menu")
        a = b.a
        p = a.p
        rows = []
        changes = []
        cache = dict(dates=b.dates, codes=np.asarray(p.codes))
        for n, (label, (x, y)) in enumerate(exclusions(a, prefix)):
            if smoke and n not in [0, 2]:
                continue
            if not early:
                old = np.load(
                    ec.DIR / ("review_" + prefix + "_cases") / "proposals.npy",
                    mmap_mode="r",
                )
                order = pd.read_csv(
                    ec.DIR / ("review_" + prefix + "_cases") / "changes.csv"
                )
                j = int(order.index[order.case == label][0])
            with (
                patch.object(a.risk, "all", a.risk.all | x),
                patch.object(a.risk, "morning", a.risk.morning | y),
                patch.object(p, "valid", p.valid & ~y),
            ):
                signals = select(a, b, early)
                book = exits.arrays(a)
                pp = []
                kk = []
                for k in KEYS:
                    v0, t, keys = scores(b, book, early, k, signals[k], n == 0)
                    rows.extend(dict(case=label, **z) for z in v0)
                    if not early:
                        j0 = {14: 0, 259: 2, 567: 3}[k]
                        require(np.array_equal(t, old[j, j0]), "另一入口的重排结果有别")
                    pp.append(t)
                    kk.append(keys)
                    changes.append(
                        dict(
                            case=label,
                            expert=k,
                            changed=int((b.picks[k] != t).sum()),
                            proposals=int((t >= 0).sum()),
                        )
                    )
                    print(
                        early,
                        n,
                        label,
                        k,
                        changes[-1],
                        round(perf_counter() - t0, 1),
                        flush=True,
                    )
                cache["p" + str(n)] = np.stack(pp)
                cache["k" + str(n)] = np.stack(kk)
                del signals, book
            gc.collect()
    if smoke:
        return
    table(out / "score.csv", pd.DataFrame(rows))
    table(out / "changes.csv", pd.DataFrame(changes))
    np.savez_compressed(out / "signals.npz", **cache)
    dump(
        out / "status.json",
        dict(
            cases=CASES,
            files={
                s: digest(out / s) for s in ("score.csv", "signals.npz", "changes.csv")
            },
        ),
    )


def inputs(prefix):
    frames = []
    params = []
    for segment in ("past", "recent"):
        path = folder(prefix) / segment
        info = json.loads((path / "status.json").read_bytes())
        require(
            tuple(info["cases"]) == CASES
            and all(digest(path / s) == h for s, h in info["files"].items()),
            "新评分文件变动",
        )
        frames.append(
            pd.read_csv(path / "score.csv", dtype={"last": str}).assign(era=segment)
        )
        with np.load(path / "signals.npz") as f:
            params.append(dict(f))
    return pd.concat(frames, ignore_index=True), params


def grades(frame):
    by = frame.set_index(["era", "split", "expert"])
    require(by.index.is_unique and set(frame.expert) == set(KEYS), "年末得分缺失或重复")
    rows = []
    for year in range(2017, 2027):
        for k in KEYS:

            def at(era, split):
                item = by.loc[(era, split, k)]
                require(int(item["last"][:4]) < year, "年度顺序偷看未来")
                return item.grade

            if year == 2017:
                grade = 0.0
            elif year < 2022:
                grade = at("past", f"until{year - 1}")
            else:
                base = (at("past", "full") + at("past", "real2020")) * 0.5
                grade = (
                    base
                    if year == 2022
                    else 0.25 * base + 0.75 * at("recent", f"until{year - 1}")
                )
            rows.append(dict(year=year, expert=k, grade=grade))
    return pd.DataFrame(rows).sort_values(
        ["year", "grade", "expert"], ascending=[True, False, True]
    )


def priorities(history, rank):
    out = np.full_like(history.order, -1)
    dates = history.dates
    for year, r in rank.groupby("year"):
        begin = max(0, int(np.searchsorted(dates, str(year) + "0101")) - 1)
        end = np.searchsorted(dates, str(year + 1) + "0101")
        require(len(r) == 3 and begin < end, "年度顺序为空")
        out[begin:end] = r.expert.to_numpy()
    require((out >= 0).all(), "有未设置优先级的日期")
    return out


def compare(prefix):
    init()
    sales = []
    daily = []
    shadows = []
    plans = []
    scores = []
    reset = []
    ranked = []
    altered = []
    h = seam.panels()
    out = folder(prefix)
    prior, params = inputs(prefix)
    check = ec.DIR / ("review_" + prefix + "_cases")
    ref = pd.read_csv(check / "accounts.csv")
    fixed = pd.read_csv(gross.DIR / "seam/summary.csv", dtype={"seed": str})
    baseline = h.order.copy()
    streams = [exclusions(q.a, prefix) for q in h.parts]
    for n, case in enumerate(CASES):
        time = perf_counter()
        past = prior[prior.case == case]
        rank = grades(past)
        ranked.append(rank.assign(case=case))
        now = priorities(h, rank)
        if n == 0:
            require(np.array_equal(now, baseline), "旧顺序未复现")
            old = h.grade.merge(rank, on=["year", "expert"])
            require(
                len(old) == 30
                and np.allclose(old.grade_x, old.grade_y, atol=1e-9, rtol=1e-9),
                "旧打分未复现",
            )
        with ExitStack() as edits:
            for q, src, stream in zip(h.parts, params, streams, strict=True):
                tag, (x, y) = next(stream)
                require(
                    tag == case
                    and np.array_equal(src["dates"], q.dates)
                    and np.array_equal(src["codes"], q.p.codes),
                    "分段时点错位",
                )
                for obj, key, after in [
                    (q, "proposals", src["p" + str(n)]),
                    (q, "k", src["k" + str(n)]),
                    (q.a.risk, "all", q.a.risk.all | x),
                    (q.a.risk, "morning", q.a.risk.morning | y),
                    (q.p, "valid", q.p.valid & ~y),
                ]:
                    edits.enter_context(patch.object(obj, key, after))
                r, t = np.where(q.proposals >= 0)
                require(
                    not q.a.risk.all[t + q.a.begin, q.proposals[r, t]].any(),
                    "新增排除后仍拟单",
                )
            require(not (h.parts[0].proposals[:, -1] >= 0).any(), "跨年新委托需另核实")
            end = len(h.dates)
            shadow, meta, tickets = seam.shadow(h, 0, end)
            shadows.append(tickets.assign(case=case))
            for label, order in [("锁定原序", baseline), ("年度重算", now)]:
                h.order = order
                for i, item in enumerate(meta):
                    name = seam.flag(item)
                    if name not in ("胜率8", "原规则", "回撤15_50", "回撤20_50"):
                        continue
                    for dual in (False, True):
                        if dual and label == "锁定原序":
                            continue
                        strategy = "双仓" if dual else "年度三买点"
                        route = seam.gate(h, shadow[i], 1, dual)
                        rule = dict(
                            case=case, priority=label, strategy=strategy, gate=name
                        )
                        for k, signals in zip(KEYS, shadow[i], strict=True):
                            if dual and k == 259:
                                continue
                            changes = (
                                np.flatnonzero(np.diff(signals.astype("int16")) != 0)
                                + 1
                            )
                            for t in changes[changes + 1 < end]:
                                plans.append(
                                    dict(
                                        **rule,
                                        expert=k,
                                        observed=h.dates[t],
                                        signal=h.dates[t + 1],
                                        enabled=bool(signals[t]),
                                    )
                                )
                        for year in range(2022, 2027):
                            begin = max(
                                h.seam,
                                int(h.dates.searchsorted(str(year) + "0101")) - 1,
                            )
                            path, c, w, o = seam.simulate(h, begin, end, route, dual)
                            result = rolling.stats(path, c, w, 0, len(path))
                            info = {**rule, "begin": year}
                            scores.append(
                                dict(
                                    **info,
                                    n=result[0],
                                    w=result[1],
                                    equity=result[2],
                                    dd=result[3],
                                )
                            )
                            if name == "原规则" and (dual or label == "锁定原序"):
                                m = ref[
                                    (ref.case == case)
                                    & (ref.algo == strategy)
                                    & (ref.begin == year)
                                ]
                                require(
                                    len(m) == 1
                                    and np.allclose(
                                        m[["n", "w", "equity", "dd"]],
                                        result,
                                        rtol=1e-10,
                                        atol=1e-10,
                                    ),
                                    "独立事件账不符",
                                )
                                reset.append(info)
                            if (
                                n == 0
                                and year in (2022, 2025, 2026)
                                and name == "胜率8"
                            ):
                                m = fixed[
                                    (fixed.seed == "2017")
                                    & (fixed.gate == name)
                                    & (fixed.delay == 1)
                                    & (fixed.strategy == strategy)
                                    & (fixed.begin == year)
                                ]
                                require(
                                    len(m) == 1
                                    and np.allclose(
                                        m[["n", "w", "equity", "dd"]],
                                        result,
                                        rtol=1e-10,
                                        atol=1e-10,
                                    ),
                                    "主结果未复现",
                                )
                            daily.append(
                                pd.DataFrame(
                                    dict(
                                        day=h.dates[begin:], nav=path, n=c, w=w, **info
                                    )
                                )
                            )
                            if len(o):
                                sales.append(o.assign(**info))
                print(
                    case,
                    label,
                    (order != baseline).any(axis=1).sum(),
                    len(scores),
                    round(perf_counter() - time, 1),
                    flush=True,
                )
        h.order = baseline
        for year in range(2022, 2027):
            t = max(h.seam, h.dates.searchsorted(str(year) + "0101") - 1)
            altered.append(
                dict(
                    case=case,
                    year=year,
                    original=">".join(map(str, baseline[t])),
                    regraded=">".join(map(str, now[t])),
                )
            )
    overview = rolling.metrics(pd.DataFrame(scores))
    for file, frame in [
        ("scores.csv", overview),
        ("orders.parquet", pd.concat(sales, ignore_index=True)),
        ("daily.parquet", pd.concat(daily, ignore_index=True)),
        ("observers.parquet", pd.concat(shadows, ignore_index=True)),
        ("transitions.csv", pd.DataFrame(plans)),
        ("ranking.csv", pd.concat(ranked, ignore_index=True)),
        ("changes.csv", pd.DataFrame(altered)),
    ]:
        table(out / file, frame)
    dump(
        out / "audit.json",
        dict(
            curves=len(overview),
            checks=len(reset),
            monthly=False,
            slots=int(prior.paths.sum()),
            verified=int(prior.checks.sum()),
            files={
                s.name: digest(s)
                for s in out.iterdir()
                if s.suffix in (".csv", ".parquet")
            },
        ),
    )


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("stage", choices=["past", "recent", "compare"])
    cli.add_argument("--smoke", action="store_true")
    cli.add_argument("--prefix", choices=["partial", "verified"], default="verified")
    opts = cli.parse_args()
    if opts.stage == "compare":
        compare(opts.prefix)
    else:
        build(opts.prefix, opts.stage == "past", opts.smoke)


if __name__ == "__main__":
    main()

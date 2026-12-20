"""对已锁定的样本时钟和完整参数空间做分段比较，赢家保留来源标记。"""

from __future__ import annotations
import numpy as np
import pandas as pd

from .signals import G, MAIN, R, GATES, S, B
from .focus import TARGETS, candidate
from .grid import Scan, fit, pick, walk, signed, EPS, GROUP
from .prices import Deals, templates, design
from .extension import Expanded, variant, label
from research.board_v4_20261220.accounts import brief

REGIONS = {
    "reg": (G, 0, "matched"),
    "proof": (G, 0, "direct"),
    "direct": (R, 0, "matched"),
    "past": (G, 20250101, "matched"),
    "main": (MAIN, 0, "matched"),
    "strict": (MAIN, 0, "direct"),
}


def reviews(scan):
    return {
        name: scan.evaluate(s, t, m, name == "reg")
        for name, (s, t, m) in REGIONS.items()
    }


def near(scan, views, key):
    """档案只保存完整参数规则和分组分布、各条件极值与入选，避免堆积重复账户。"""
    u = scan.u
    if key == "risk":
        fields = GROUP
        center = (scan.meta.wday == 3) & (scan.meta.hday == 120) & (scan.meta.cut == 70)
    elif key == "deals":
        fields = ["template", "discount", "bp", "wait"]
        center = scan.center()
    else:
        fields = ["strategy", "discount", "bp", "wait", "leader", "other", "trail"]
        center = scan.center
    labels = [scan.meta[k] for k in fields]
    sr = {name: brief(u.q[S], s, m, t or None) for name, (s, t, m) in REGIONS.items()}
    pieces = []
    for name, f in views.items():
        z = f.groupby(labels, sort=False)
        part = z.score.agg(n="size", score_med="median", score_hi="max")
        part["gain_med"] = z.gain.median()
        part["dd_med"] = z.dd.median()
        part["dd_hi"] = z.dd.max()
        ref = sr[name]
        win = f.win + EPS >= ref["win"]
        better = f.gain > ref["gain"] + EPS
        safer = f.dd < ref["dd"] - EPS
        part["more"] = better.groupby(labels, sort=False).sum()
        part["safer"] = safer.groupby(labels, sort=False).sum()
        part["both"] = (better & safer).groupby(labels, sort=False).sum()
        part["all3"] = (win & better & safer).groupby(labels, sort=False).sum()
        ctr = pd.concat([scan.meta[fields], f], axis=1)[center].set_index(fields)
        assert not ctr.index.duplicated().any() and len(ctr) == len(part)
        for col in ("gain", "win", "dd", "cuts", "n", "w"):
            part["center_" + col] = ctr[col]
        pieces.append(part.add_prefix(name + "_"))
    table = pd.concat(pieces, axis=1).reset_index()
    compare = []
    base_ids = np.arange(len(scan.meta))
    if key == "expanded":
        segments = np.array_split(base_ids, len(TARGETS))
        places = dict(zip(TARGETS, segments, strict=True))
        for strategy, ids in places.items():
            for anchor in (S, B, "C"):
                if strategy == anchor:
                    continue
                src = places[anchor]
                assert np.array_equal(
                    scan.meta.iloc[src, 1:].values, scan.meta.iloc[ids, 1:].values
                )
                for name, f in views.items():
                    a = f.iloc[ids].reset_index(drop=True)
                    b = f.iloc[src].reset_index(drop=True)
                    diff = (1 + a.gain) / (1 + b.gain) - 1
                    more = diff > EPS
                    safer = a.dd + EPS < b.dd
                    compare.append(
                        dict(
                            test=strategy,
                            base=anchor,
                            period=name,
                            n=len(diff),
                            better=more.sum(),
                            safer=safer.sum(),
                            both=(more & safer).sum(),
                            all3=(more & safer & (a.win + EPS >= b.win)).sum(),
                            mid=diff.median(),
                            q10=diff.quantile(0.1),
                            q90=diff.quantile(0.9),
                            dd_diff=(a.dd - b.dd).median(),
                            win_diff=(a.win - b.win).median(),
                        )
                    )
    if key == "risk":
        grouping = [
            ("all", base_ids),
            ("soft", base_ids[(scan.meta.keep > 0) & (scan.meta.keep < 100)]),
            ("skip", base_ids[scan.meta.keep == 0]),
        ]
        grouping += [(g, base_ids[scan.meta.gate.eq(g)]) for g in GATES]
    else:
        col = "template" if key == "deals" else "strategy"
        grouping = [("all", base_ids)] + [
            (g, base_ids[scan.meta[col].eq(g)]) for g in scan.meta[col].unique()
        ]
    digest = []
    records = []
    for k, ids in grouping:
        z = views["reg"].iloc[ids]
        a = views["main"].iloc[ids]
        r = views["direct"].iloc[ids]
        better = z.gain > sr["reg"]["gain"] + EPS
        safer = z.dd < sr["reg"]["dd"] - EPS
        joint = better & safer
        med = (a.gain > sr["main"]["gain"] + EPS) & (a.dd < sr["main"]["dd"] - EPS)
        now = (r.gain > sr["direct"]["gain"] + EPS) & (r.dd < sr["direct"]["dd"] - EPS)
        digest.append(
            dict(
                space=key,
                subset=k,
                n=len(ids),
                more=better.sum(),
                safer=safer.sum(),
                same_weight_all=(joint & (z.win + EPS >= sr["reg"]["win"])).sum(),
                reg_both=joint.sum(),
                main_both=med.sum(),
                recent_both=now.sum(),
                reg_main=(joint & med).sum(),
                reg_recent=(joint & now).sum(),
                g10=z.gain.quantile(0.1),
                median=z.gain.median(),
                g90=z.gain.quantile(0.9),
                dd=z.dd.median(),
                win=z.win.median(),
                peak=z.gain.max(),
            )
        )
        for chosen, order in (
            ("reg_score", z.score),
            ("reg_gain", z.gain),
            ("main_score", a.score),
            ("proof_score", views["proof"].score.iloc[ids]),
        ):
            for rank, idx in enumerate(order.nlargest(3).index, 1):
                row = dict(
                    subset=k,
                    sort=chosen,
                    rank=rank,
                    id=idx,
                    **scan.meta.loc[idx].to_dict(),
                )
                for name, grid in views.items():
                    row.update(
                        {
                            name + "_" + fld: grid.at[idx, fld]
                            for fld in ("w", "n", "gain", "win", "dd", "score")
                        }
                    )
                records.append(row)
    res = {key + "_groups": table, key + "_top": pd.DataFrame(records)}
    if compare:
        res["matched_params"] = pd.DataFrame(compare)
    return res, digest


def search(u):
    import gc

    results = {}
    counts = []
    messages = []
    specs = {}
    calendar = {}
    picks = {}

    def note(tag, source, text, rule):
        messages.append(dict(tag=tag, source=source, rule=text))
        picks[tag] = rule

    def save(scan, name):
        views = reviews(scan)
        d, rows = near(scan, views, name)
        results.update(d)
        counts.extend(rows)
        scan.test()
        return views

    scan = Scan(u)
    base = scan.proposals("fixed")
    results["risk_pre"] = base
    for how, tag in [("soft", "A"), ("replace", "F"), ("skip", "J")]:
        row = pick(base, how)
        specs[tag] = row
        note(tag, "pre_2023", signed(row), fit(u, row))
        if how != "skip":
            note(tag + "_avg", "pre_2023", signed(row) + "_blend", fit(u, row, True))
    for name in ("expand", "post"):
        result, table = walk(scan, name)
        calendar["annual_" + name] = result
        results["walk_" + name] = table
    initial = scan.calibrate([(G, 20250101, 1.0)])
    results["risk_reselect"] = initial
    for how, tag in [
        ("soft", "rerank"),
        ("replace", "rerank_new"),
        ("skip", "rerank_skip"),
    ]:
        row = pick(initial, how)
        specs[tag] = row
        note(tag, "first_post", signed(row), fit(u, row))
    v = save(scan, "risk")
    for tag, mask in [
        ("K", scan.meta.keep == 0),
        ("Q", (scan.meta.keep > 0) & (scan.meta.keep < 100)),
    ]:
        idx = v["reg"].score[mask].idxmax()
        trial = scan.row(idx)
        chosen = candidate(u, tag)
        np.testing.assert_array_equal(chosen[1][0].p, trial[1][0].p)
    for tag in ("K", "Q", "D", "P", "C"):
        note(tag, "retrospective", str(TARGETS[tag]), candidate(u, tag))
    cases = templates(scan, base)
    p = Deals(u, cases)
    pre = p.proposals("fixed")
    results["prices_pre"] = pre
    for table, prefix, kind in (
        (pre, "", "pre_2023"),
        (p.calibrate([(G, 20250101, 1.0)]), "first_", "first_post"),
    ):
        for tag, idx in p.selections(table).items():
            row = p.meta.loc[idx]
            specs[prefix + tag] = row
            note(prefix + tag, kind, p.title(row), p.row(idx))
    save(p, "deals")
    monthly = [s.paths[G, 0, "matched"] for s in (scan, p)]
    del scan, p, v
    gc.collect()
    print(
        "首轮与报价扩展完成，正在计算 317,520 组持有、价格、预算与市场条件", flush=True
    )
    ex = Expanded(u)
    earlier = ex.pick()
    results["expanded_pre"] = earlier
    w = save(ex, "expanded")
    frozen = int(earlier.id.iloc[0])
    all_best = int(w["reg"].score.idxmax())
    best_fixed = int(w["reg"].score.loc[ex.is_base].idxmax())
    soft = int(w["reg"].score.loc[ex.meta.strategy.isin(["Q", "D", "P"])].idxmax())
    q25 = int(w["reg"].score.loc[ex.is_base & ex.meta.strategy.eq("Q")].idxmax())
    for tag, idx in [
        ("split_price", frozen),
        ("W", all_best),
        ("W_fixed", best_fixed),
        ("W_soft", soft),
        ("Q_size", q25),
    ]:
        row = ex.meta.loc[idx]
        specs[tag] = row
        note(
            tag,
            "first_post" if tag == "split_price" else "retrospective",
            label(row),
            ex.row(idx),
        )
        if tag in ("W", "W_soft", "W_fixed", "Q_size"):
            for counterpart in (B, S, "C"):
                test = row.copy()
                test["strategy"] = counterpart
                specs[tag + "_" + counterpart] = test
                note(tag + "_" + counterpart, "paired", label(test), variant(u, test))
    monthly.append(ex.paths[G, 0, "matched"])
    results["search_counts"] = pd.DataFrame(counts)
    results["definitions"] = pd.DataFrame(messages)
    return results, picks, specs, calendar, monthly


def recover(u, specs):
    q = u.fixed()
    for name, rec in specs.items():
        if "strategy" in rec:
            q[name] = variant(u, rec)
        elif "template" in rec:
            q[name] = design(u, rec)
        else:
            q[name] = fit(u, rec)
            if name in ("A", "F"):
                q[name + "_avg"] = fit(u, rec, True)
    for name in ("C", "Q", "K", "D", "P"):
        q[name] = candidate(u, name)
    return q

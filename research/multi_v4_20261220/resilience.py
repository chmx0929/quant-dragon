"""低相关筛选与最差两次补充漏单。只在裁掉测试行情后选参数，完整历史只用于事后评估。"""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from math import ceil
from time import monotonic

import numpy as np
import pandas as pd
from numba import njit, prange

from . import audit, joint, metrics, priority, tilts, timing, universe
from .engine import SCENES, sim, walk
from .execution import intraday
from .rules import REF
from .search import PERIODS
from .universe import MAIN, G, R

THRESHOLD = tuple(k / 10 for k in range(-2, 7))
GATES = tuple(product(("short", "long", "mean", "max"), THRESHOLD)) + (("any", 1.0),)
MODES = (0, 1, 2, 10)
EXITS = (0, 9, 10, 3)
ANCHORS = (G, 20250101, 20260101)
PICK = ("Absolute", "Edge")


def models(f):
    w = REF["W"]
    v = tilts.series(f)
    return {
        "S": REF["S"],
        "D2": REF["D2"],
        "W": w,
        "Safety": REF["Safety"],
        "WK14": w._replace(weight=1),
        "WKflat": w._replace(weight=0),
        "Kamount": tilts.apply(
            REF["Safety"]._replace(gate=1, trail=2), v.index(("amount", 1, 0.30)), f
        ),
        "Sgap": tilts.apply(REF["S"], v.index(("gapmin40", 1, 0.30)), f),
    }


def matrix(roster):
    rules = []
    indices = []
    for i, r in enumerate(roster.values()):
        for ex, cap, size in product(EXITS, priority.CAPS, priority.SCALES):
            rules.append(
                r._replace(
                    rooms=2, priority=1, test=13, secondary=ex, cap=cap, addon=size
                )
            )
            indices.append(i)
    return np.array(rules, float), np.array(indices, np.int32)


def rho(t, name, cut):
    # 把阈值移到零点，使用已有的非正相关检查。其余过滤和风险预算不读取变换值。
    x = t.corr
    if name == "any":
        return np.zeros_like(x[0])
    if name == "mean":
        return (x[0] + x[1]) * 0.5 - cut
    if name == "max":
        return np.maximum(x[0], x[1]) - cut
    return x[int(name == "long")] - cut


def mapped(t, key):
    name, cut = GATES[key]
    return t._replace(corr=np.stack([rho(t, name, cut), t.corr[1]]))


@njit(cache=True)
def mark(v, n):
    p = (v[3] * v[4] + 5) / (v[4] + 10)
    return v[6] + 0.5 * (p - 0.5) + 0.1 * np.log1p(v[1]) * 242 / n - v[2]


@njit(parallel=True, cache=True)
def assess(t, lo, stop, b, ix, mode, ref, minimum, active):
    # 每一条新单的位置由原始主估价确定。漏单后允许新替代信号，后续资金按当时可见状态再定。
    out = np.zeros((len(b), 22))
    levels = (0, 1, 2, 10)
    for i in prange(len(b)):
        pick = np.empty(1, np.int32)
        pick[0] = i
        parent = np.empty(1, np.int32)
        parent[0] = ix[i]
        zero = np.zeros((stop, 2), np.int32)
        n = stop - lo
        valid = True
        worst = delta = 1.0e10
        score = change = 1.0e10
        a = 0
        size = 0
        v, days = walk(t, b, pick, lo, stop, 0, zero, 1)
        for k, z in enumerate(levels):
            value = walk(t, b, pick, lo, stop, z, zero, 0)[0] if k else v
            if value[4] < minimum:
                valid = False
            point = mark(value, n)
            score = min(score, point)
            change = min(change, point - mode[ix[i], k])
        for j in range(11):
            out[i, j] = v[j]
        out[i, 11] = score
        out[i, 12] = change
        valid = valid and v[9] >= active and v[10] >= active
        if not valid:
            continue
        dates = np.flatnonzero(days[:, 13] > 0) + lo
        before, prior = walk(t, ref, parent, lo, stop, 0, zero, 1)
        org = mark(before, n)
        for start in range(len(dates)):
            u = dates[start]
            for step in range(start, len(dates)):
                e = dates[step]
                zero[u, 0] = zero[e, 0] = -1
                z = walk(t, b, pick, lo, stop, 0, zero, 0)[0]
                m = mark(z, n)
                cmp = org
                if prior[u - lo, 7] or prior[e - lo, 7]:
                    cmp = mark(walk(t, ref, parent, lo, stop, 0, zero, 0)[0], n)
                zero[u, 0] = zero[e, 0] = 0
                if m < worst:
                    worst = m
                    out[i, 17] = t.day[u]
                    out[i, 18] = t.day[e]
                if m - cmp < delta:
                    delta = m - cmp
                    out[i, 19] = t.day[u]
                    out[i, 20] = t.day[e]
                size += 1
                a += int(m > cmp + 1.0e-10)
        out[i, 13] = 1.0
        out[i, 14] = min(score, worst)
        out[i, 15] = min(change, delta)
        out[i, 16] = size
        out[i, 21] = a
    return out


COLS = (
    "score gain dd win n vol sharpe active gross added multi before relative valid absolute edge "
    "outages low1 low2 edge1 edge2 positive"
).split()


def run_window(a, bank, period):
    # 物理去掉未来的日行情及申报表，缩窄预算列后再逐个阈值枚举。
    t, trim = timing.slice_rules(a, bank)
    start, stop = PERIODS[period]
    lo, hi = t.day.searchsorted((start, stop or 20990101))
    t = timing.short(t, hi, True)
    b, idx = matrix(trim)
    amount = len(b)
    assert amount * len(GATES) == 18944
    ref = np.array(list(trim.values()), float)
    base = np.empty((len(trim), len(MODES)))
    for j, r in enumerate(trim.values()):
        for k, h in enumerate(MODES):
            z = sim(t, r, start, SCENES[h], keep=False)
            base[j, k] = mark(tuple(z.values()), hi - lo)
    allrows = []
    for j in range(len(GATES)):
        x = assess(
            mapped(t, j),
            lo,
            hi,
            b,
            idx,
            base,
            ref,
            ceil(8 * (hi - lo) / 242),
            ceil(3 * (hi - lo) / 242),
        )
        df = pd.DataFrame(x, columns=COLS)
        df["parent"] = np.asarray(list(bank))[idx]
        df["gate_id"] = j
        df["action"] = np.arange(amount)
        df["window"] = period
        df["criterion"] = GATES[j][0]
        df["cut"] = GATES[j][1]
        allrows.append(df)
    full = pd.concat(allrows, ignore_index=True)
    good = full[full.valid == 1]
    assert len(good)
    picked = {}
    real = matrix(bank)[0]
    for name in PICK:
        pos = good[name.lower()].idxmax()
        rr = full.loc[pos]
        picked[name] = (priority.view(real[rr.action]), int(rr.gate_id))
    return full, picked


def advance(t, policy):
    # 静态或逐年重选的规则均在信号日确定资格。只有新买条件读取相关性。
    if not isinstance(policy, dict):
        r, i = policy
        return (mapped(t, i) if i >= 0 else t), r
    chosen = {day: r for day, (r, _) in policy.items()}
    corr = t.corr.copy()
    for day, (_, code) in sorted(policy.items()):
        if code < 0:
            continue
        k = t.day.searchsorted(day)
        corr[0, k:] = rho(t, *GATES[code])[k:]
    return t._replace(corr=corr), chosen


def singles(pair):
    if isinstance(pair, dict):
        return {i: singles(z) for i, z in pair.items()}
    return joint.single(pair[0]), -1


def extra_checks(t, r, a, b, point, base):
    # 独立 Python 版本核实入选点的最不利冲击日期，另一套账核对最差相对分。
    m = a.tape.day.searchsorted(G)
    blocked = np.zeros((len(t.day), 2), np.int32)
    days = [int(point[b + "1"]), int(point[b + "2"])]
    blocked[t.day.searchsorted(days), 0] = -1
    x, z = audit.slow(replace(a, tape=t), r, G, "matched", shock=blocked)
    ref = joint.single(r)
    val = sim(t, r, shock=blocked)[1]
    v = sim(t, ref, shock=blocked, keep=False)
    primary = mark(tuple(val.values()), len(t.day) - m)
    secondary = mark(tuple(v.values()), len(t.day) - m)
    np.testing.assert_allclose(x.nav, sim(t, r, shock=blocked)[0].nav, atol=1e-9)
    expected = (
        min(point.before, primary)
        if b == "low"
        else min(point.relative, primary - secondary)
    )
    assert abs(expected - base) < 1.0e-10
    return dict(
        missing="|".join(map(str, sorted(set(days)))),
        score_absolute=primary,
        score_relative=primary - secondary,
        base_gain=v["gain"],
        base_dd=v["dd"],
        base_sharpe=v["sharpe"],
        **metrics.measure(x),
    )


def reports(a, f, bank, selected, grid):
    coarse = priority.mainset()[0]
    linked = joint.create(f)[2]
    policies = {
        "PeakSR": (priority.view(coarse[109455]), -1),
        "PeakGain": (priority.view(linked[721966]), -1),
        "NextSR": (priority.view(linked[672907]), -1),
    }
    assert policies["PeakSR"][0].test == 13
    for name in PICK:
        policies["Fault" + name] = selected["Reg"][name]
        policies["Early" + name] = selected["Pre"][name]
        policies["Walk" + name] = {
            d: selected[tag][name]
            for d, tag in zip(ANCHORS, ("Pre", "Post24", "Post25"), strict=True)
        }
    for k, rule in list(policies.items()):
        policies["Without_" + k] = singles(rule)
    annual = []
    trades = []
    cash = []
    records = []
    evidence = []
    intraday_rows = []
    checks = []
    outage = []
    for k, policy in policies.items():
        for start, (r, j) in (
            policy.items() if isinstance(policy, dict) else [(0, policy)]
        ):
            how, level = (
                GATES[j]
                if j >= 0
                else (("short", 0.0) if r.test == 13 else ("native", np.nan))
            )
            records.append(
                dict(
                    tag=k,
                    start=start,
                    criterion=how,
                    cut=level,
                    parent=next(
                        (h for h, m in bank.items() if m == joint.single(r)), ""
                    ),
                    **r._asdict(),
                )
            )
        t, r = advance(a.tape, policy)
        copy = replace(a, tape=t)
        for start in (G, MAIN, R):
            if isinstance(r, dict) and start < G:
                continue
            for mode in (
                SCENES if start == G else ("matched", "direct", "five", "joint")
            ):
                daily, metrics_raw = sim(t, r, start, mode)
                metrics.validate(daily, metrics_raw)
                annual.extend(
                    dict(tag=k, origin=start, mode=mode, **v)
                    for v in metrics.years(daily)
                )
                if start == G and mode in ("matched", "direct", "five", "joint"):
                    d, book, err = audit.verify(copy, r, start, mode)
                    checks.append(dict(tag=k, mode=mode, max_diff=err))
                    if mode == "matched":
                        trades.append(book["trades"].assign(tag=k))
                        evidence.append(book["tickets"].assign(tag=k))
                        intraday_rows.append(
                            dict(tag=k, **intraday(a, d, book["marks"]))
                        )
                        cash.append(d.reset_index().assign(tag=k))
        if k in ("FaultAbsolute", "FaultEdge"):
            family = k[5:].lower()
            z = grid[(grid.window == "Reg") & (grid.valid > 0)]
            choice = z.loc[z[family].idxmax()]
            for b, key in (("low", "absolute"), ("edge", "edge")):
                outcome = extra_checks(t, r, a, b, choice, choice[key])
                outage.append(dict(tag=k, reason=key, **outcome))
    x = pd.DataFrame(annual)
    y = x[(x.origin == G) & x.year.eq(0) & x["mode"].eq("matched")].set_index("tag")
    # 两个原始单点直接与主研究预先计算出的全体候选最大值核对。
    baseline = sim(a.tape, REF["D2"], G, keep=False)
    columns = pd.read_csv(universe.HERE / "results" / "multiple.csv")
    for label, field in (("PeakSR", "sharpe"), ("PeakGain", "growth")):
        bound = columns[(columns.ref == "D2") & (columns.test == field)].best.unique()
        assert len(bound) == 1
        actual = (
            y.loc[label, "sharpe"] - baseline["sharpe"]
            if field == "sharpe"
            else np.log1p(y.loc[label, "gain"]) - np.log1p(baseline["gain"])
        )
        np.testing.assert_allclose(actual, bound[0], atol=1.0e-9)
    out = dict(
        cor_annual=x,
        cor_trades=pd.concat(trades, ignore_index=True),
        cor_orders=pd.concat(evidence, ignore_index=True),
        cor_bound=pd.DataFrame(intraday_rows),
        cor_checks=pd.DataFrame(checks),
        cor_ledger=pd.concat(cash, ignore_index=True),
        cor_cases=pd.DataFrame(outage),
        cor_policy=pd.DataFrame(records),
    )
    out.update(controls(a, bank, policies, out))
    return out


def run():
    start = monotonic()
    a = universe.source()
    f = tilts.factors(a)
    bank = models(f)
    a = tilts.append(a, f)
    periods = {}
    rows = []
    choices = []
    for label in ("Pre", "Post24", "Post25", "Reg"):
        grid, points = run_window(a, bank, label)
        rows.append(grid)
        periods[label] = points
        eligible = grid[grid.valid > 0]
        print(
            "漏单",
            label,
            len(eligible),
            int(eligible.outages.sum()),
            round(monotonic() - start, 2),
            flush=True,
        )
        for key in PICK:
            u = eligible.loc[eligible[key.lower()].idxmax()]
            choices.append(
                dict(
                    name=key,
                    cases=len(grid),
                    eligible=len(eligible),
                    positive_edge=(eligible.edge > 0).sum(),
                    **u.to_dict(),
                )
            )
    full = pd.concat(rows, ignore_index=True)
    z = reports(a, f, bank, periods, full)
    from .highpoints import check

    check(a, bank, full)
    z.update(cor_grid=full, cor_picks=pd.DataFrame(choices))
    return z


def controls(a, bank, policies, out):
    """预先写明的固定交叉，不再挑权重。风险、持仓和漏单均按账户重新计算。"""
    from . import blend, companion
    from .counterfactual import remove

    trades = out["cor_trades"]
    ledgers = {k: v.set_index("day") for k, v in out["cor_ledger"].groupby("tag")}
    rows = []
    for tag, policy in policies.items():
        tape, r = advance(a.tape, policy)
        no = advance(a.tape, singles(policy))[1]
        lots = trades[trades.tag == tag]
        for name, items in [
            ("top3", lots.nlargest(3, "log")),
            ("extra2", lots[lots["add"]].nlargest(2, "log")),
            ("events", lots[lots.buy.isin((20260512, 20250819))]),
            ("zte", lots[lots.buy == 20250819]),
        ]:
            days = items.buy.tolist()
            if name == "events":
                days = [20260512, 20250819]
            elif name == "zte":
                days = [20250819]
            if not len(days):
                continue
            off = remove(tape, days)
            g, _ = sim(tape, r, shock=off)
            base = sim(tape, no, shock=off, keep=False)
            rows.append(
                dict(
                    tag=tag,
                    event=name,
                    dates="|".join(map(str, days)),
                    names="|".join(items.name),
                    original_log_share=items["log"].sum()
                    / np.log(ledgers[tag].nav.iloc[-1]),
                    base_gain=base["gain"],
                    base_dd=base["dd"],
                    base_sr=base["sharpe"],
                    **metrics.measure(g),
                )
            )
    t, left = advance(a.tape, policies["FaultEdge"])
    assert GATES[policies["FaultEdge"][1]] == ("short", 0.1)
    assert joint.single(left) == REF["S"]
    src = replace(a, tape=t)
    results = []
    perday = []
    names = []
    floor = []
    cases = []
    for start in (G, MAIN, R):
        for scene in SCENES if start == G else ("matched", "direct", "five", "joint"):
            cache = {}
            for label, lhs in (("S20", left), ("S", REF["S"])):
                for other in ("W", "WK14"):
                    rhs = bank[other]
                    tag = label + "+" + other
                    g, z, h, x, y, c = companion.full(
                        src, (lhs, rhs), start, scene, cache
                    )
                    results.extend(
                        dict(tag=tag, origin=start, mode=scene, conflicts=c, **v)
                        for v in metrics.years(g)
                    )
                    if start != G or scene != "matched":
                        continue
                    ledgers[tag] = g
                    perday.append(
                        g[
                            [
                                "nav",
                                "cash",
                                "gross",
                                "sold",
                                "bought",
                                "won",
                                "held",
                                "release",
                                "used",
                            ]
                        ]
                        .reset_index()
                        .assign(tag=tag)
                    )
                    names.append(z.assign(tag=tag))
                    floor.append(dict(tag=tag, **blend.detail(src, x, y, g, h)))
                    for event, dates in [
                        ("top3", [20250520, 20241024, 20241121]),
                        ("events", [20260512, 20250819]),
                        ("zte", [20250819]),
                    ]:
                        shock = remove(t, dates)
                        u, v, _ = blend.align(
                            src, {"l": lhs, "r": rhs}, "l", "r", start, scene, shock
                        )
                        blocked = blend.combine(u, v, 0.5, True)[0]
                        exp = companion.quick(t, lhs, rhs, fail=shock)
                        m = metrics.measure(blocked)
                        np.testing.assert_allclose(
                            [m[k] for k in exp], list(exp.values()), atol=1e-9
                        )
                        cases.append(dict(tag=tag, event=event, **m))
    df = pd.DataFrame(results)
    # 与原组合中的 S+W 在同样口径下对账。
    original = pd.read_csv(universe.HERE / "results" / "duo.csv")
    old = original[(original.tag == "S+W") & original.reset & (original.part == 0.5)]
    keys = ["origin", "mode", "year"]
    compare = "gain dd n win vol sharpe multi".split()
    expect = old.set_index(keys)
    latest = df[df.tag == "S+W"].set_index(keys).loc[expect.index]
    np.testing.assert_allclose(
        latest[compare], expect[compare], atol=1e-9, equal_nan=True
    )
    return dict(
        cor_removed=pd.DataFrame(rows),
        cor_pair=df,
        cor_pair_days=pd.concat(perday, ignore_index=True),
        cor_pair_lots=pd.concat(names, ignore_index=True),
        cor_pair_inside=pd.DataFrame(floor),
        cor_pair_misses=pd.DataFrame(cases),
        cor_neutral=companion.keep_trades(ledgers),
    )

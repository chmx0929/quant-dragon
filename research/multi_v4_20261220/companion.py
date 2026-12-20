"""限制最高投入、去掉振幅，改变同股报价或起点。检验配对结果对执行细节的依赖。"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from . import audit, blend, tilts
from .engine import clock, sim
from .joint import single
from .marginal import KEY, LEFT, RIGHT
from .metrics import measure, years
from .paired import fast
from .rules import REF, SCENES, STRESS
from .universe import MAIN, G, R

DISTURB = (*STRESS, "tick", "late", "joint", "eight", "adverse", "strictOpen")


def rules(q):
    # 用有实际报价和卖法的参数冻结简化对照。S 权重编号 0 由 partial() 构造，仅用于此附加检验。
    left, right = q[LEFT], q[RIGHT]
    out = {
        KEY: (left, right),
        "NoSide": (single(left), right),
        "AmountMix": (q["joint_Protect"], right),
        "Capped": (left._replace(cap=0.50), right._replace(cap=0.50)),
        "NoFactors": (left._replace(weight=1), right._replace(weight=3)),
        "NoFactors50": (
            left._replace(weight=1, cap=0.5),
            right._replace(weight=3, cap=0.5),
        ),
    }
    for label, left_rule, r in (
        ("SK", left, right),
        ("SW", left, REF["W"]),
        ("DW", left._replace(gate=0), REF["W"]),
    ):
        a = left_rule._replace(cap=0.50, weight=0)
        b = r._replace(cap=0.50, weight=0)
        out[label + "50"] = (a, b)
        out[label + "50NoSide"] = (single(a)._replace(cap=0.50), b)
    return out


def partial(a):
    x = a.tape
    # 该列在原网格内不使用，原 S 使用 1 号振幅。本对照只保留原本的减半条件和市场资格。
    z = x.budget.copy()
    z[4, 0] = a.meta.old.to_numpy() * np.where(a.meta.S_cut, 0.5, 1.0)
    assert np.array_equal(z[4, 0] > 0, z[4, 1] > 0)
    return replace(a, tape=x._replace(budget=z))


def quick(t, left, right, start=G, mode="matched", fail=None, to=None):
    if fail is None:
        fail = np.zeros((len(t.day), 2), np.int8)
    lo, hi = t.day.searchsorted([start, to or 20990101])
    val = fast(t, *clock(t, left), *clock(t, right), lo, hi, SCENES.index(mode), fail)
    return dict(zip(("gain", "dd", "vol", "sharpe", "mean_gross"), val, strict=True))


def full(a, p, start, mode, cache):
    left, right = p
    x, y, clashes = blend.align(
        a, {left: left, right: right}, left, right, start, mode, cache=cache
    )
    d, z, w = blend.combine(x, y, 0.5, True)
    exp = quick(a.tape, *p, start, mode)
    val = measure(d)
    np.testing.assert_allclose(list(exp.values()), [val[k] for k in exp], atol=1e-10)
    return d, z, w, x, y, clashes


def lean(a, early, q):
    params = rules(q)
    p = partial(a)
    old = partial(early)
    static = []
    paths = []
    interval = []
    for start in (G, MAIN, R, 20110101):
        src = old if start == 20110101 else p
        for mode in (
            DISTURB if start == G else (STRESS[:2] if start == 20110101 else STRESS)
        ):
            cache = {}
            for tag, pair in params.items():
                g, z, w, x, y, c = full(src, pair, start, mode, cache)
                share = (
                    x.path.fraction * x.path.nav * np.r_[w[0][1:], w[0][-1]]
                    + y.path.fraction * y.path.nav * np.r_[w[1][1:], w[1][-1]]
                ) / g.nav
                # 下个交易日若有重分，上一晚冻结金额按重分后的绝对净值换算。
                if max(pair[0].cap, pair[1].cap) <= 0.5:
                    assert share.max() <= 0.5 + 1.0e-10 and g.gross.min() >= -1.0e-10
                static.extend(
                    dict(
                        tag=tag,
                        origin=start,
                        mode=mode,
                        conflicts=c,
                        split=int((z.pieces > 1).sum()),
                        max_frozen=share.max(),
                        **r,
                    )
                    for r in years(g)
                )
                if start == G and mode == "matched":
                    interval.append(dict(tag=tag, **blend.detail(src, x, y, g, w)))
                    paths.append(
                        g[["nav", "cash", "held", "bought", "sold", "won", "gross"]]
                        .assign(tag=tag, freeze=share)
                        .reset_index()
                    )
    return dict(
        lean=pd.DataFrame(static),
        lean_days=pd.concat(paths, ignore_index=True),
        lean_inside=pd.DataFrame(interval),
    )


def joined(a, q, start, mode, preference):
    """只在两边都发出同股新单的晚上统一报价。逐次只改最早尚未处理的晚间决定，禁止先看次日成交。"""
    orders = [{}, {}]
    lo = a.tape.day.searchsorted(start)
    failed = [np.zeros((len(a.tape.day), 2), np.int32) for _ in range(2)]
    t = a.tape
    code = t.code[lo:]
    part = {}

    def rerun(side):
        r = q[(LEFT, RIGHT)[side]]
        book, data = audit.slow(
            a, r, start, mode, shock=failed[side], bid_overrides=orders[side]
        )
        part[side] = blend.pack(a, book, data)

    rerun(0)
    rerun(1)
    before = -1
    changes = 0
    blocked = 0
    while True:
        x, y = part[0], part[1]
        dates = np.flatnonzero(
            ((x.actual | y.actual) & (code >= 0)) & (t.day[lo:] > before)
        )
        for j in dates:
            i = j + lo
            day = int(t.day[i])
            if i + 1 >= len(t.day):
                continue
            before = day
            if x.actual[j] and y.actual[j] and t.leg[i]:
                # 两侧突破额外折让分别是 0 和 20 个基点，S 的补充仓亦为 0。
                assert q[LEFT].br == 0 and q[LEFT].secondary == 9 and q[RIGHT].br == 20
                side = 0 if preference == "strict" else 1
                orders[side][day] = 20 if side == 0 else 0
                changes += 1
            elif x.actual[j] and y.positions[j, code[j]]:
                side = 0
                failed[side][i + 1, 0] = -1
                blocked += 1
            elif y.actual[j] and x.positions[j, code[j]]:
                side = 1
                failed[side][i + 1, 0] = -1
                blocked += 1
            else:
                continue
            rerun(side)
            break
        else:
            break
    g, z, _ = blend.combine(part[0], part[1], 0.5, True)
    common = x.lots.merge(y.lots, on=["symbol", "buy"])
    assert (common.bid_x == common.bid_y).all() and (
        common.paid_x == common.paid_y
    ).all()
    assert len(common) == sum(z.pieces > 1)
    return dict(
        setting=preference,
        changes=changes,
        split=len(common),
        blocked=blocked,
        **measure(g),
    )


def sensitivities(a, f, q):
    from research.regime_v4_20261219.evidence import limits

    left_rule, r = q[LEFT], q[RIGHT]
    pairs = [("default", left_rule, r)]
    for side, key in ((0, "S"), (1, "K")):
        parent = (left_rule, r)[side]
        choices = {
            "life_l": [5, 7],
            "life_b": [parent.life_b - 1, parent.life_b + 1],
            "trail": [parent.trail - 1, parent.trail + 1],
            "la": [10, 20],
            "br": [10, 30] if side else [10, 20],
            "record": [6, 9, 15, 18, 24, 0],
            "lift": [0, 25 if side else 40],
            "base": [0.40, 0.45],
            "minsize": [0.025, 0.10],
        }
        if not side:
            choices.update(
                cap=[0.625, 0.75, 1.0],
                addon=[0.5, 0.75],
                secondary=[1, 7, 10, 11, 12, 13, 15],
                test=[5, 11, 26, 28, 32],
            )
        for k, values in choices.items():
            for val in values:
                rule = parent._replace(**{k: val})
                if k == "lift" and val == 0:
                    rule = rule._replace(wait=0)
                pairs.append(
                    (
                        f"{key}_{k}_{val}",
                        left_rule if side else rule,
                        rule if side else r,
                    )
                )
        _, name, direction, _ = tilts.decode(parent.weight, f)
        for level in (0.15, 0.45):
            rule = tilts.apply(
                parent._replace(weight=3 if side else 1),
                tilts.series(f).index((name, direction, level)),
                f,
            )
            pairs.append(
                (
                    f"{key}_scale_{level}",
                    left_rule if side else rule,
                    rule if side else r,
                )
            )
    rows = []
    for start in (G, MAIN, R):
        for mode in STRESS:
            for name, left, right in pairs:
                rows.append(
                    dict(
                        start=start,
                        mode=mode,
                        change=name,
                        **quick(a.tape, left, right, start, mode),
                    )
                )
    high = []
    _, daily = limits()
    daily = daily.reindex(a.tape.day)
    old = daily.board.rolling(5).sum().ge(60).to_numpy()
    newer = daily.older_top.rolling(5).sum().ge(60).to_numpy()
    assert (old == a.meta.S_cut).all()
    t = a.tape
    base = t.budget[4, 1] * np.where(old, 2.0, 1.0)
    scaled = np.minimum(base * (1 + 0.3 * f.gapmin40.to_numpy()), 1.25)
    for rule, mask in [
        ("old", old),
        ("mature", newer),
        ("none", np.zeros_like(old)),
        ("D2", t.weak),
    ]:
        weights = t.budget.copy()
        weights[4, left_rule.weight] = (
            np.rint(2500 * scaled * np.where(mask, 0.5, 1.0)) / 2500
        )
        if rule == "old":
            assert np.array_equal(
                weights[4, left_rule.weight], t.budget[4, left_rule.weight]
            )
        for start in (G, MAIN, R):
            for mode in STRESS:
                z = quick(t._replace(budget=weights), left_rule, r, start, mode)
                high.append(
                    dict(
                        start=start,
                        mode=mode,
                        rule=rule,
                        count=mask[t.day >= start].sum(),
                        **z,
                    )
                )
        del weights
    both = []
    for start in (G, MAIN, R):
        for mode in STRESS:
            for how in ("strict", "loose"):
                both.append(
                    dict(start=start, mode=mode, **joined(a, q, start, mode, how))
                )
    return dict(
        neighborhood=pd.DataFrame(rows),
        board_switch=pd.DataFrame(high),
        same_order=pd.DataFrame(both),
    )


def windows(a, q):
    """冷启动、相同长度、连续漏单三类反例，任何情景均保留原卖出责任。"""
    src = partial(a)
    t = src.tape
    choose = {
        k: v
        for k, v in rules(q).items()
        if k
        in (KEY, "Capped", "AmountMix", "NoSide", "SK50", "SK50NoSide", "NoFactors")
    }
    choices = {
        **{
            k: q[k]
            for k in (*REF, "MixSolo", "MixTogether", "MixAll", "MixBestVol", "MixRich")
        },
        **choose,
    }
    dates = t.day
    lo = dates.searchsorted(G)
    months, starts = np.unique(dates[lo:] // 100, return_index=True)
    starts = starts + lo
    stops = np.r_[starts, len(dates)]
    out = []
    for tag, b in choices.items():

        def metric(i, end, mode, failure=None):
            stop = int(dates[end]) if end < len(dates) else 0
            if tag in choose:
                return quick(t, *b, int(dates[i]), mode, failure, stop)
            v = sim(t, b, int(dates[i]), mode, stop, shock=failure, keep=False)
            return dict(
                gain=v["gain"],
                dd=v["dd"],
                vol=v["vol"],
                sharpe=v["sharpe"],
                mean_gross=v["gross"],
            )

        for mode in STRESS:
            for j, i in enumerate(starts):
                if i + 242 <= len(dates):
                    for pane, end in (("cold", len(dates)), ("year", i + 242)):
                        out.append(
                            dict(
                                tag=tag,
                                mode=mode,
                                pane=pane,
                                first=dates[i],
                                last=dates[end - 1],
                                days=end - i,
                                **metric(i, end, mode),
                            )
                        )
                if j + 3 <= len(months):
                    end = stops[j + 3]
                    faults = np.zeros((len(dates), 2), np.int8)
                    faults[i:end, 0] = -1
                    out.append(
                        dict(
                            tag=tag,
                            mode=mode,
                            pane="skip",
                            first=dates[i],
                            last=dates[end - 1],
                            days=end - i,
                            **metric(lo, len(dates), mode, faults),
                        )
                    )
    return dict(windows=pd.DataFrame(out))


def comparison(a, q, lean_days):
    """等风险归因的第二种算法。只在账户空仓后留出固定比例现金，交易集合与相对仓位完全不变。"""
    store = {
        k: sim(a.tape, q[k], G)[0]
        for k in (
            *REF,
            "Pair",
            "Half",
            "MixAll",
            "MixBestVol",
            "MixSolo",
            "MixTogether",
            "MixRich",
        )
    }
    store.update({k: g.set_index("day") for k, g in lean_days.groupby("tag")})
    return keep_trades(store)


def keep_trades(store):
    """不改变任一交易，在每次空仓后用固定份额继续，余款只留现金。"""
    data = []
    for tag, g in store.items():
        high = 0.15
        values = g.nav.to_numpy()
        flat = g.held.to_numpy() == 0
        starts = np.r_[0, np.flatnonzero(flat[:-1]) + 1]
        ends = np.r_[starts[1:], len(g)] - 1
        index = np.repeat(np.arange(len(starts)), ends + 1 - starts)
        ratios = values / np.r_[1.0, values[ends[:-1]]][index]

        def fixed(rate):
            active = ratios * rate
            gross = 1.0 - rate + active
            multiplier = np.r_[1.0, gross[ends[:-1]].cumprod()]
            nav = multiplier[index] * gross
            z = g.copy()
            z["nav"] = nav
            z["gross"] = g.gross * active / gross
            z["cash"] = nav * (1 - z.gross)
            z["orders"] = z["delayed"] = z["added"] = 0
            return z

        np.testing.assert_allclose(fixed(1.0).nav, g.nav, atol=1e-10)
        before = measure(fixed(1.0))
        low = 0.0
        top = 1.0
        for _ in range(34 if before["vol"] > high else 0):
            c = (top + low) / 2
            nav = fixed(c).nav.to_numpy()
            v = np.std(nav / np.r_[1.0, nav[:-1]] - 1, ddof=1) * np.sqrt(242)
            if v > high:
                top = c
            else:
                low = c
        frame = fixed(top)
        assert (frame.cash >= -1e-10).all()
        for r in years(frame):
            if r["year"] == 0:
                assert r["n"] == before["n"] and r["w"] == before["w"]
                assert abs(min(high, before["vol"]) - r["vol"]) < 1e-9
            data.append(
                dict(
                    tag=tag,
                    part=top,
                    **{
                        k: r[k]
                        for k in (
                            "year",
                            "w",
                            "n",
                            "gain",
                            "win",
                            "dd",
                            "vol",
                            "sharpe",
                            "mean_gross",
                            "downside",
                            "sortino",
                            "calmar",
                        )
                    },
                )
            )
    return pd.DataFrame(data)


def run(a, early, f, q):
    out = lean(a, early, q)
    print("对照冷启动、季度漏单和买价。", flush=True)
    out.update(windows(a, q))
    out["idle_cash"] = comparison(a, q, out["lean_days"])
    out.update(sensitivities(a, f, q))
    return out


def check_pairs(a, q):
    """逐个切断交易日，检查当时的资金复位、同股互斥与持仓。只比较已经发生的收益。"""
    from .robust import components
    from .timing import short, slice_rules

    desired = (*blend.DUOS, ("RollTrainS", "RollTrainK"), ("frozenS", "frozenK"))
    chosen = components(q)
    t, trim = slice_rules(a, {key: chosen[key] for pair in desired for key in pair})
    lo = t.day.searchsorted(G)
    fault = np.zeros((len(t.day), 2), np.int8)
    count = 0
    maximum = 0.0
    for j, mode in enumerate(STRESS):
        cache = {}
        for left, right in desired:
            x, y, _ = blend.align(a, chosen, left, right, G, mode, cache=cache)
            g = blend.combine(x, y, 0.5, True)[0]
            pair = [clock(t, trim[tag]) for tag in (left, right)]
            d = g.nav / g.nav.shift(fill_value=1) - 1.0
            v = d.expanding().std() * np.sqrt(242.0)
            sr = (242 * d.expanding().mean() / v).where(v > 1.0e-11, 0.0)
            expected = np.column_stack(
                [g.nav - 1, g.dd.expanding().max(), v, sr, g.gross.expanding().mean()]
            )
            found = []
            assert g.nav.iloc[0] == 1 and g.gross.iloc[0] == 0
            for end in range(lo + 2, len(t.day) + 1):
                u = short(t, end)
                (lb, li), (rb, ri) = pair
                found.append(
                    fast(u, lb, li[:end], rb, ri[:end], lo, end, j, fault[:end])
                )
            err = np.max(np.abs(np.asarray(found) - expected[1:]))
            assert err < 1.0e-8, (mode, left, right, err)
            maximum = max(maximum, err)
            count += len(found)
    print("双账户按交易日截断", count, "次，最大误差", maximum, flush=True)


def additional():
    """只读已封存的参数与订单，所有行情与时点重新从原件恢复。"""
    import hashlib
    import json

    from . import marginal, priority, universe
    from .rules import Rule

    path = universe.HERE / "results"
    meta = json.loads((path / "manifest.json").read_bytes())

    def inputs(name):
        file = name + ".csv"
        assert (
            hashlib.sha256((path / file).read_bytes()).hexdigest()
            == meta[file]["sha256"]
        )
        return pd.read_csv(path / file)

    q = {}
    for row in inputs("policy").to_dict("records"):
        rule = priority.view([row[k] for k in Rule._fields])
        if row["effective"] == 0:
            q[row["tag"]] = rule
        else:
            q.setdefault(row["tag"], {})[row["effective"]] = rule
    assert all(q[k] == r for k, r in REF.items())
    a = universe.source()
    f = tilts.factors(a)
    a = tilts.append(a, f)
    past = universe.source(True)
    past = tilts.append(past, tilts.factors(past, True))
    print("单独重放补充仓成交子集。", flush=True)
    v = marginal.run(a, q, inputs("tickets"))
    print("重放简化组合和早期账户。", flush=True)
    v.update(run(a, past, f, q))
    check_pairs(a, q)
    return v

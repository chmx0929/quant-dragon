"""候选冻结后核验真实成交边界。仅作反证，禁止在本组敏感性中重新择优。"""

from __future__ import annotations

from dataclasses import replace
from hashlib import sha256

import numpy as np
import pandas as pd

from research.multi_v4_20261220 import engine, metrics

from . import allocation as al
from . import allocation_check as ac
from . import basis as b
from . import catalog as cat
from . import challenge_fills as fills
from . import defense, failures, reprice, rotation_report, suite
from . import portfolio as po
from . import rotation as rt

PIN = "6f438e501cc63056a801e75b4801a01365f34af71e497f529319ac7fd1a47da1"
LOCKED = ("Four_H_Kpair", "Four_H_G50")
BASE = (*LOCKED, "Four_Kpair", "Four_GK")
MODES = ("matched", "direct", "five", "joint", "late")
ANCHORS = (
    *b.REF,
    "Original",
    "G",
    "K",
    "K15W",
    "HK",
    "HK15W",
    "H_Kpair",
    "H_G50",
    "GK",
    "WK",
    "Kpair",
)


def states(a):
    t = a.tape
    index = np.arange(len(t.day))
    source = {
        "all": t.code >= 0,
        "old": a.meta.old.to_numpy(bool),
        "mature": a.meta.gate.to_numpy(bool),
        "afterK": a.meta.gate.to_numpy(bool) & ~t.skip,
    }
    np.testing.assert_array_equal(source["all"], source["old"] | source["mature"])
    signals = {}
    for k, flag in source.items():
        for n in (3, 4, 5, 6, 8):
            cnt = np.r_[0, flag.cumsum()]
            count = cnt[index] - cnt[np.maximum(0, index - n)]
            for i in index:
                assert count[i] == sum(flag[max(0, i - n) : i])
            signals[k + str(n)] = count
    return pd.DataFrame(
        {
            "day": t.day,
            "symbol": np.where(t.code >= 0, a.names[t.code], ""),
            "leg": t.leg,
            "high": a.meta.S_cut.to_numpy(bool),
            **source,
            **signals,
        }
    ).set_index("day")


def variants(q, p):
    for test, key, arm, delta in reprice.tweaks(p):
        yield test, key, arm, delta
    # 不变更市场门，只在原 K 预算族内核对相邻成交额倾斜。高板减半仍在原处。
    for arm in ("left", "right"):
        rule = getattr(p, arm)
        if rule.gate != 1:
            continue
        for label, m in (("HK", 0.30), ("HK15", 0.15)):
            if q[label].weight != rule.weight:
                x = replace(p, **{arm: rule._replace(weight=q[label].weight)})
                yield x, "turnover_to", arm, m


def sensitivity(a, f, q, opts, methods, frame):
    rows = []
    range_rows = []
    alone = []
    t = a.tape
    for start in (b.G, b.MAIN, b.R):
        lo = t.day.searchsorted(start)
        for mode in MODES:
            for key in ("G", "W", "K", "K15W", "HK", "HK15W"):
                g, _ = engine.sim(t, q[key], start, mode)
                for v in metrics.years(g):
                    alone.append(dict(origin=start, mode=mode, tag=key, **v))
            for tag in LOCKED:
                series = methods[tag]
                p = rt.describe(opts, series)
                _, _, center, slope = series[0]
                w = ac.switches(a, f, series, start)[:, 0].copy()
                g, expected, _ = rt.view(a, f, opts, series, start, mode)
                np.testing.assert_array_equal(w, g.target)
                base_x, base_y, _ = al.getpaths(t, p, start, mode)
                common = dict(tag=tag, origin=start, mode=mode)
                for col in frame.columns:
                    if not col[-1].isdigit():
                        continue
                    use = np.where(
                        frame[col].to_numpy()[lo:] > 0, center + slope, center - slope
                    )
                    if col == "all4":
                        np.testing.assert_array_equal(w, use)
                    z = po.assemble(base_x, base_y, use, True, False)[1]
                    range_rows.append(
                        dict(
                            **common,
                            indicator=col,
                            flips=int(
                                ((use != w) & (g.orders > 0) & (g.held == 0)).sum()
                            ),
                            **al.result(z),
                        )
                    )
                for test, k, arm, step in variants(q, p):
                    x, y, c = al.getpaths(t, test, start, mode)
                    # 扰动的是左侧在两状态下的目标份额，不改变是否开户或成交的信号时点。
                    use = w + step if k == "share" else w
                    z = po.assemble(x, y, use, True, False)[1]
                    if k == "center":
                        np.testing.assert_allclose(z, expected, atol=1.0e-9)
                    rows.append(
                        dict(
                            **common,
                            field=k,
                            arm=arm,
                            shift=step,
                            blocked=c,
                            **al.result(z),
                        )
                    )
    assert {v["indicator"] for v in range_rows} == {
        k + str(n) for k in ("all", "old", "mature", "afterK") for n in (3, 4, 5, 6, 8)
    }
    return dict(
        final_neighbors=pd.DataFrame(rows),
        final_state=pd.DataFrame(range_rows),
        final_solo=pd.DataFrame(alone),
    )


def guards(original, a, f, q, opts, methods):
    rows = []
    t = a.tape
    data = defense.flags(original)
    data["off"] = np.zeros(len(t.day), bool)
    # H 只改 K 子账户。G 是完全相同的原 S 市场资格和高板减仓。
    for label, mask in data.items():
        probe, r = defense.reduce(original, q, mask)
        opt = defense.simple(r)
        for tag in LOCKED:
            series = methods[tag]
            p = rt.describe(opt, series)
            for origin in (b.G, b.MAIN, b.R):
                lo = t.day.searchsorted(origin)
                target = ac.switches(a, f, series, origin)[:, 0].copy()
                for mode in MODES:
                    x, y, c = al.getpaths(probe.tape, p, origin, mode)
                    actual = np.logical_or(x[:, 7], y[:, 7])
                    # 只统计 K 两侧实际买入遇到该防守条件的信号。不同臂买同代码时只算一次。
                    bought = (y[:, 7] > 0) | ((x[:, 7] > 0) & (p.left.gate == 1))
                    masked = bought & np.r_[False, mask[lo:-1]]
                    z = po.assemble(x, y, target, True, False)[1]
                    if label in ("off", "H60"):
                        check = (
                            {"Four_H_Kpair": "Four_Kpair", "Four_H_G50": "Four_GK"}[tag]
                            if label == "off"
                            else tag
                        )
                        np.testing.assert_allclose(
                            z,
                            rt.view(a, f, opts, methods[check], origin, mode)[1],
                            atol=1.0e-9,
                        )
                    rows.append(
                        dict(
                            tag=tag,
                            origin=origin,
                            mode=mode,
                            guard=label,
                            buys=actual.sum(),
                            count=masked.sum(),
                            dates=" ".join(map(str, t.day[lo:][masked])),
                            **al.result(z),
                        )
                    )
    return pd.DataFrame(rows)


def remove(a, f, q, opts, methods):
    """整只证券的所有下单机会一并取消。其它侧同步被拒买，保留信号信息，不递补。"""
    t = a.tape
    ix = failures.calendar(t)
    symbols = t.code[ix - 1]
    codes = np.unique(symbols)
    focus = [("none", "none", 0, [])]
    focus.extend(("symbol", "single", 1, [c]) for c in codes)
    source = pd.concat(
        [
            suite.table(k, folder)
            for k, folder in (
                ("deals", "accounts"),
                ("rot_deals", "rotation"),
                ("high_deals", "defensive"),
            )
        ],
        ignore_index=True,
    )
    agg = source.groupby(["symbol", "tag"]).log.sum().unstack(fill_value=0)
    for k in ("W", "Original", "K", "H_Kpair", "H_G50", *LOCKED):
        for other in (
            ("own", "Original", "H_Kpair", "H_G50", "W") if k in LOCKED else ("own",)
        ):
            z = agg[k] - (0 if other == "own" else agg[other])
            for n in (1, 2, 3, 5):
                top = z[z > 1.0e-10].nlargest(n).index
                chosen = a.names.searchsorted(top)
                assert len(chosen) > 0
                np.testing.assert_array_equal(a.names[chosen], top)
                focus.append((k, other, n, chosen))
    rows = []
    shock = np.zeros((len(focus), len(t.day), 2), np.int8)
    by_code = dict(zip(source.symbol, source.name))
    base = []
    for j, (k, ref, h, selected) in enumerate(focus):
        rejected = ix[np.isin(symbols, selected)]
        shock[j, rejected, 0] = -1
        names = [by_code.get(a.names[c], a.names[c]) for c in selected]
        base.append(
            dict(
                case=j,
                source=k,
                ref=ref,
                requested=h,
                n_codes=len(selected),
                signals=len(rejected),
                symbols=" ".join(a.names[selected]),
                names=" ".join(names),
            )
        )
    for mode in ("matched", "joint"):
        for tag in (*ANCHORS, *methods):
            v = (
                ac.scenario(a, f, opts, methods[tag], shock, mode)
                if tag in methods
                else failures.scenario(a, q, opts, tag, shock, mode)
            )
            if tag in methods:
                for j in (0, v[:, 0].argmin(), v[:, 1].argmax()):
                    g = rt.view(a, f, opts, methods[tag], b.G, mode, shock[j])[0]
                    result = metrics.measure(g)
                    np.testing.assert_allclose(
                        v[j], [result[k] for k in failures.FIELDS], atol=1.0e-9
                    )
            for j, meta in enumerate(base):
                rows.append(
                    dict(
                        tag=tag,
                        mode=mode,
                        **meta,
                        **dict(zip(failures.FIELDS, v[j], strict=True)),
                    )
                )
    return pd.DataFrame(rows)


def evidence(a, f, opts, methods, frame):
    data = {}
    for tag in LOCKED:
        series = methods[tag]
        for mode in ("matched", "joint", "late", "direct", "five"):
            g, e, proof = ac.proof(a, f, opts, series, b.G, mode)
            path = g.join(
                frame[["symbol", "high", "all4", "afterK4", "old4", "mature4"]]
            )
            first = path.left_fraction.shift()
            np.testing.assert_array_equal(
                path.reset.to_numpy().astype(bool),
                ((path.held == 0) & (path.orders > 0)).shift(fill_value=False),
            )
            path["transfer"] = np.where(
                path.reset > 0, (path.target.shift() - first) * path.nav.shift(), 0
            )
            for arm, p in enumerate(e.parts):
                letter = ("left", "right")[arm]
                path[letter + "_value"] = path[letter + "_units"] * p.path.nav
                path[letter + "_cash"] = path[letter + "_units"] * p.path.cash
                path[letter + "_reserve"] = p.path.fraction
                delta = (
                    path[letter + "_units"] - path[letter + "_units"].shift()
                ) * p.path.nav.shift()
                np.testing.assert_allclose(
                    delta.fillna(0),
                    path.transfer * (1 if arm == 0 else -1),
                    atol=1.0e-9,
                )
            path["fresh"] = np.where(
                (path.held == 0) & (path.orders > 0), path.target, path.left_fraction
            )
            path["budget"] = (
                path.fresh * path.left_reserve + (1 - path.fresh) * path.right_reserve
            )
            np.testing.assert_allclose(path.budget, path.reserved, atol=1.0e-10)
            np.testing.assert_allclose(
                path.left_value + path.right_value, path.nav, atol=1.0e-10
            )
            assert (path.used <= path.cash.shift(fill_value=1) + 1.0e-10).all()
            assert not proof["parts"]["add"].any()
            for k, z in dict(book=path.reset_index(), **proof).items():
                data.setdefault("final_" + k, []).append(z.assign(tag=tag, mode=mode))
    return {k: pd.concat(v, ignore_index=True) for k, v in data.items()}


def run(a, f, q, opts):
    assert (
        sha256(
            (b.HERE / "FINAL_PLAN.md").read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        == PIN
    )
    q, opts = cat.extend(q, opts, f)
    original = a
    a, opts = rotation_report.load(a, f, q, opts)
    _, qh = defense.reduce(original, q, defense.flags(original)["H60"])
    methods, ff = rotation_report.define(
        {k: suite.table(k, "rotation") for k in ("rot_choices", "freq_picks")}, a, f
    )
    methods = {k: methods[k] for k in BASE}
    frame = states(a)
    data = {"final_signals": frame.reset_index()}
    data.update(evidence(a, ff, opts, methods, frame))
    data.update(sensitivity(a, ff, qh, opts, methods, frame))
    data["final_guards"] = guards(original, a, ff, q, opts, methods)
    data["final_remove"] = remove(a, ff, qh, opts, methods)
    print("重新核对同股价格、首次延卖和中断。", flush=True)
    data["final_unify"] = fills.unify(a, ff, opts, methods)
    data["final_delay"] = fills.combined(a, ff, qh, opts, methods)
    data["final_pause"] = fills.pressure(a, ff, opts, methods)
    return data, {
        "final_signals",
        "final_book",
        "final_marks",
        "final_remove",
        "final_decisions",
        "final_neighbors",
    }
